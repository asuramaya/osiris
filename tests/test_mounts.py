"""Durable mounts: identity that survives a server bounce.

The in-memory registry dies with the process, and the process dies routinely (deploys, an
OOM-kill); every bounce used to wipe every agent's identity at once. These tests drive
the durable half (agent_mounts) and the re-attach path: a call that misses the in-memory
cache recovers its identity from the table by the client's job_dir header, transparently,
with a FRESH transcript read (never a stale copy of the stored model).
"""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import mounts
from src.orchestrator.agents import resolve_identity
from src.orchestrator.capture import open_thread
from src.parsers.base import EvidenceClass

_SD = EvidenceClass.SELF_DECLARED.value


def _async_const(value: Any):
    """A monkeypatch replacement for an async function that just returns `value`. Matches
    `cwd_of_transcript`'s async signature after the blocking-transcript-read guard fix."""
    async def _fn(root: Any = None, job_dir: Any = None) -> Any:
        return value
    return _fn


async def test_save_find_upsert(actions: Actions) -> None:
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/aaaa1111", agent_id="agent:aaaa1111",
                            project="osiris", cwd="/repo/osiris", model="claude-fable-5",
                            session_key="sid:one")
    rec = await mounts.find_mount(p, job_dir="/x/jobs/aaaa1111")
    assert rec is not None
    assert rec.agent_id == "agent:aaaa1111" and rec.project == "osiris"
    assert await mounts.find_mount(p, job_dir="/never/mounted") is None
    # upsert: a re-mount moves the row, it never duplicates it
    await mounts.save_mount(p, job_dir="/x/jobs/aaaa1111", agent_id="agent:aaaa1111",
                            project="osiris", cwd="/repo/osiris", model="claude-opus-4-8",
                            session_key="sid:two")
    rec2 = await mounts.find_mount(p, job_dir="/x/jobs/aaaa1111")
    assert rec2 is not None and rec2.model == "claude-opus-4-8"
    assert await p.fetchval("SELECT count(*) FROM agent_mounts") == 1


async def test_agent_liveness_answers_for_the_soul_not_the_numeral(
    actions: Actions,
) -> None:
    """Lineage-aware liveness (the null-then-live flap): machinery
    legitimately re-points a mount row between generations of one identity (the liveness
    promotion follows the head; greets rewrite). A probe for -iii must not read dead
    because the row momentarily wears -iv. The greet ledger's yield check is pinned
    here beside its consumer."""
    await mounts.save_mount(actions.pool, job_dir="/j/soulprobe",
                            agent_id="agent:ab12cd34-iv", project="p", cwd="/w",
                            model=None, session_key=None)
    out = await mounts.agent_liveness(actions.pool, "agent:ab12cd34-iii")
    assert out["live"] is True and out["last_seen"] is not None
    # a different identity stays invisible: the rollup never crosses lineages
    other = await mounts.agent_liveness(actions.pool, "agent:feed0001")
    assert other["live"] is False and other["last_seen"] is None
    # the greet ledger: a fresh stamp yields; expiry (or a short id) never does
    mounts.note_greeting("cafe0123-4000-8000-0000-000000000000")
    assert mounts.greeted_within_grace("cafe0123-4000-8000-0000-000000000000") is True
    assert mounts.greeted_within_grace("cafe0123-4000-8000-0000-000000000000",
                                       grace=0.0) is False
    assert mounts.greeted_within_grace("short") is False
    mounts._GREETS.clear()


async def test_agent_liveness_exact_never_crosses_generations(actions: Actions) -> None:
    """`agent_liveness_exact`'s WHOLE reason to exist, the exact inverse of
    `agent_liveness`'s own lineage-aware promise above: a real example showed
    a historical ancestor several generations behind the current head must read dead on
    its own exact id even though its lineage's CURRENT generation is live right now,
    which is exactly the false positive `agent_liveness`'s widening would produce."""
    await mounts.save_mount(actions.pool, job_dir="/j/soulprobe2",
                            agent_id="agent:ab99cd99-xii", project="p", cwd="/w",
                            model=None, session_key=None)
    widened = await mounts.agent_liveness(actions.pool, "agent:ab99cd99-ii")
    assert widened["live"] is True  # the lineage-wide check DOES cross generations
    exact = await mounts.agent_liveness_exact(actions.pool, "agent:ab99cd99-ii")
    assert exact["live"] is False and exact["last_seen"] is None
    # the exact id itself still reads live on its own mount row
    same = await mounts.agent_liveness_exact(actions.pool, "agent:ab99cd99-xii")
    assert same["live"] is True and same["last_seen"] is not None


async def test_agent_liveness_ever_mounted_survives_a_stale_row(actions: Actions) -> None:
    """`ever_mounted` (from a post-reboot finding): a real
    agent_mounts row existing at all, however stale, is a distinct, positive fact from
    `live`. An agent whose row went cold across a reboot must still read ever_mounted=True,
    the fact a caller needs to avoid the false 'never mounted' claim; a truly unknown
    identity reads ever_mounted=False, same as live=False."""
    await mounts.save_mount(actions.pool, job_dir="/j/coldsoul", agent_id="agent:coldsoul01",
                            project="p", cwd="/w", model=None, session_key=None)
    await actions.pool.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '2 hours' "
        "WHERE agent_id='agent:coldsoul01'")
    out = await mounts.agent_liveness(actions.pool, "agent:coldsoul01")
    assert out["live"] is False and out["ever_mounted"] is True
    never = await mounts.agent_liveness(actions.pool, "agent:trulyneverm1")
    assert never["live"] is False and never["ever_mounted"] is False


async def test_agent_liveness_ever_mounted_survives_the_mount_row_itself_vanishing(
    actions: Actions,
) -> None:
    """The real example (from a post-reboot finding): the agent_mounts row can be
    GONE (a sweep, or a reboot leaving the cache empty), not merely stale, so mount_seen
    alone would then wrongly read ever_mounted=False. A durable anchor_sid assertion
    (record_session_anchor, stamped once per real session, never swept) is the fact that
    must survive: proof a real session bound to this identity at least once."""
    a = await actions.create_or_find_object("Agent", "agent:sweptmount1", "test")
    await actions.assert_property(a, "anchor_sid:cafebabe", "cafebabe00001234", "test",
                                  datetime.now(UTC), 0.9, evidence_class=_SD)
    out = await mounts.agent_liveness(actions.pool, "agent:sweptmount1")
    assert out["live"] is False and out["ever_mounted"] is True


async def test_agent_liveness_reads_a_session_derived_holder_whose_row_was_swept(
    actions: Actions, tmp_path, monkeypatch,
) -> None:
    """A session-derived identity (the agent id is the first eight characters of its own
    session id) is deliberately never written to the anchor ledger, so when a sweep
    releases its mount row the liveness read found no row, no ledger entry, and no
    transcript to stat, and a message to that live seat's holder was told the addressee had
    never mounted. Its own id is the transcript lookup key: a transcript the session wrote
    proves both that it mounted before and, when fresh, that it is live now."""
    from src.config import settings as settings_mod

    class _FakeSettings:
        osiris_transcripts = str(tmp_path)

    monkeypatch.setattr(settings_mod, "get_settings", lambda: _FakeSettings())
    sid8 = "c0ffee" + "11"
    mounts._transcript_index_cache.clear()
    await actions.create_or_find_object("Agent", f"agent:{sid8}", "test")
    cold = await mounts.agent_liveness(actions.pool, f"agent:{sid8}")
    assert cold["live"] is False and cold["ever_mounted"] is False   # no transcript yet
    proj = tmp_path / "-some-project"
    proj.mkdir()
    (proj / f"{sid8}-0000-4000-8000-000000000000.jsonl").write_text("{}\n")
    mounts._transcript_index_cache.clear()
    out = await mounts.agent_liveness(actions.pool, f"agent:{sid8}")
    assert out["live"] is True and out["ever_mounted"] is True
    # a named lineage keeps its own contract: its eight characters are not a session id
    named = await mounts.agent_liveness(actions.pool, f"agent:seat-{sid8}")
    assert named["ever_mounted"] is False
    mounts._transcript_index_cache.clear()


async def test_agent_liveness_ignores_a_stale_miner_stamped_last_active(
    actions: Actions,
) -> None:
    """A real case that reproduces the exact live shape: a FRESH
    mount row alongside an ANCIENT `last_active` property stamped once by the session
    miner and never refreshed since (source_id='session-miner', months old). Pre-fix,
    `agent_liveness` blended the two via `freshest_liveness_ts`'s own max(), correct
    when both signals are trustworthy, but the miner's stamp never updates for a
    lineage's later generations, so it is not a competing LIVE signal at all, just a
    permanent historical fact masquerading as one. This must never make a live agent
    read as dead, and must never need the stale property to read as live either."""
    agent = await actions.create_or_find_object(
        "Agent", "agent:cupidflap01", "fleet-observer")
    ancient = (datetime.now(UTC) - timedelta(days=60)).isoformat()
    await actions.assert_property(agent, "last_active", ancient, "session-miner",
                                  datetime.now(UTC), 0.9, evidence_class=_SD)
    await mounts.save_mount(actions.pool, job_dir="/x/jobs/cupidflap01",
                            agent_id="agent:cupidflap01", project="network",
                            cwd="/home/asuramaya/.osiris/seats/workerh", model=None,
                            session_key=None)
    out = await mounts.agent_liveness(actions.pool, "agent:cupidflap01")
    assert out["live"] is True
    # the ancient last_active must never surface as the reported timestamp either:
    # last_seen must come from the fresh mount row, not the two-month-old property.
    assert out["last_seen"] != ancient


async def test_agent_liveness_stale_last_active_never_manufactures_a_false_live(
    actions: Actions,
) -> None:
    """The reverse control: no mount row at all, only that same ancient last_active
    property. Must read dead. Pre-fix this already read dead too (the stale timestamp
    fails `is_live`'s own 15-minute window), but it is worth pinning explicitly: the fix
    must never accidentally manufacture a false-live from a signal it no longer trusts,
    in either direction."""
    agent = await actions.create_or_find_object(
        "Agent", "agent:cupidflap02", "fleet-observer")
    ancient = (datetime.now(UTC) - timedelta(days=60)).isoformat()
    await actions.assert_property(agent, "last_active", ancient, "session-miner",
                                  datetime.now(UTC), 0.9, evidence_class=_SD)
    out = await mounts.agent_liveness(actions.pool, "agent:cupidflap02")
    assert out["live"] is False


def test_freshest_transcript_mtime_walks_the_tree_exactly_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A regression in `classification_laws_heartbeat`: the
    FIRST version of `_freshest_transcript_mtime` walked the tree (`root.rglob(...)`) ONCE PER sid.
    For a lineage carrying thousands of `anchor_sid` rows, that turned one liveness
    check into thousands of full-tree walks (about 1s each, measured live), long
    enough to hold `arq_worker._boot_lock` for the cron's whole run and starve every
    sibling behind it. This pins the fix directly: the walk itself must happen AT MOST
    ONCE per call, no matter how many sids are requested."""
    calls = 0
    real_walk = mounts.jsonl_files

    def counting_walk(root: Path) -> Any:
        nonlocal calls
        calls += 1
        return real_walk(root)

    monkeypatch.setattr(mounts, "jsonl_files", counting_walk)
    (tmp_path / "-repo").mkdir()
    (tmp_path / "-repo" / "aaaa1111-0000-0000-0000-000000000001.jsonl").write_text("{}\n")
    sids = [f"aaaa1111-0000-0000-0000-{i:012d}" for i in range(4000)]
    sids[0] = "aaaa1111-0000-0000-0000-000000000001"  # the one real file, buried among 4000
    result = mounts._freshest_transcript_mtime(tmp_path, sids)
    assert result is not None
    assert calls == 1  # one walk total, never one per sid


async def test_lineage_transcript_mtime_caps_to_the_freshest_anchor_sids(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fix point 2: consulting a lineage's ENTIRE anchor_sid ledger is
    unbounded, so this caps to `MAX_ANCHOR_SIDS_FOR_LIVENESS_CHECK` freshest rows by
    `observed_at`. A transcript for a sid OUTSIDE that cap (older than the freshest N)
    must never surface; one for a sid INSIDE it must."""
    agent = await actions.create_or_find_object("Agent", "agent:cappedsid1", "test")
    now = datetime.now(UTC)
    total = mounts.MAX_ANCHOR_SIDS_FOR_LIVENESS_CHECK + 5
    for i in range(total):
        sid = f"bbbb2222-0000-0000-0000-{i:012d}"
        observed = now - timedelta(minutes=total - i)  # i=0 is the OLDEST
        await actions.assert_property(agent, f"anchor_sid:{sid[:8]}", sid, "test",
                                      observed, 0.9, evidence_class=_SD)
    oldest_sid = f"bbbb2222-0000-0000-0000-{0:012d}"
    fresh_sid = f"bbbb2222-0000-0000-0000-{total - 1:012d}"
    # each half gets its OWN root (follow-up finding: `_transcript_index` caches
    # the tree walk per-root for a TTL, so two reads sharing one root within that window
    # would reuse the first root's cached index regardless of what the second half wrote)
    root_a, root_b = tmp_path / "a", tmp_path / "b"
    root_a.mkdir()
    root_b.mkdir()
    # a transcript for the OLDEST sid (outside the cap) must be invisible
    (root_a / f"{oldest_sid}.jsonl").write_text("{}\n")
    monkeypatch.setenv("OSIRIS_TRANSCRIPTS", str(root_a))
    assert await mounts._lineage_transcript_mtime(actions.pool, "agent:cappedsid1") is None
    # the FRESHEST sid (well inside the cap) must be found
    (root_b / f"{fresh_sid}.jsonl").write_text("{}\n")
    monkeypatch.setenv("OSIRIS_TRANSCRIPTS", str(root_b))
    ts = await mounts._lineage_transcript_mtime(actions.pool, "agent:cappedsid1")
    assert ts is not None


_LIVENESS_UNIT_MULTIPLE = 25


async def test_agent_liveness_resolves_fast_against_thousands_of_anchor_sids(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The acceptance test for this fix: a lineage with 4,000 anchor_sid rows (a
    real lineage carried 4,478) must resolve liveness within a small multiple of one plain
    read of those rows (measured about 1x here) against a fake tree, the exact shape
    that, pre-fix, held the worker's boot lock for the better part of an hour and starved
    every sibling cron behind it."""
    import time

    monkeypatch.setenv("OSIRIS_TRANSCRIPTS", str(tmp_path))
    agent = await actions.create_or_find_object("Agent", "agent:hugelineag", "test")
    now = datetime.now(UTC)
    rows = []
    for i in range(4000):
        sid = f"cccc3333-0000-0000-0000-{i:012d}"
        rows.append((agent, f"anchor_sid:{sid[:8]}", sid, "test",
                    now - timedelta(minutes=4000 - i), 0.9, "self_declared", True))
    async with actions.pool.acquire() as conn, conn.transaction():
        await conn.executemany(
            "INSERT INTO current_assertions (object_id, name, value, source_id, "
            " observed_at, confidence, evidence_class, is_current) "
            "VALUES ($1, $2, $3, $4, $5, $6, $7, $8)", rows)
    freshest_sid = f"cccc3333-0000-0000-0000-{3999:012d}"
    (tmp_path / f"{freshest_sid}.jsonl").write_text("{}\n")

    # THE YARDSTICK: one plain read of the same 4,000 rows on this box, this minute. The
    # fixed bound this test once had measured the machine; the pre-fix code was a
    # per-row round trip, which costs thousands of these reads, so a multiple of one read
    # tells a slow box from a slow function.
    async with actions.pool.acquire() as conn:
        t0 = time.monotonic()
        await conn.fetch(
            "SELECT value FROM current_assertions WHERE object_id = $1 AND is_current", agent)
        unit = time.monotonic() - t0
    t0 = time.monotonic()
    out = await mounts.agent_liveness(actions.pool, "agent:hugelineag")
    elapsed = time.monotonic() - t0

    assert elapsed < max(unit * _LIVENESS_UNIT_MULTIPLE, 0.05), (
        f"agent_liveness took {elapsed:.3f}s; one read of the same rows took {unit:.4f}s, "
        f"so the allowance was {_LIVENESS_UNIT_MULTIPLE}x that")
    assert out["live"] is True


def test_freshest_liveness_ts_and_is_live_are_the_one_shared_decision() -> None:
    """The pure decision every liveness reader defers to, superseding an earlier
    two-signal design: `agent_mounts.last_seen` alone, kept
    fresh by `liveness.py`'s own per-minute transcript-mtime sweep, never blended
    against a graph property a one-time miner pass can leave stale for months. This
    pins the shared function's own behavior directly, no database required."""
    now = datetime(2026, 8, 13, 12, 0, tzinfo=UTC)
    assert mounts.freshest_liveness_ts(now - timedelta(minutes=5)) == now - timedelta(minutes=5)
    assert mounts.freshest_liveness_ts(None) is None
    # the shared window: 15 minutes, neither more nor less
    assert mounts.is_live(now - timedelta(minutes=14, seconds=59), now=now) is True
    assert mounts.is_live(now - timedelta(minutes=15, seconds=1), now=now) is False
    assert mounts.is_live(None, now=now) is False


async def test_project_last_seen_feeds_the_listener_probe(actions: Actions) -> None:
    p = actions.pool
    assert await mounts.project_last_seen(p, "ghost-town") is None
    await mounts.save_mount(p, job_dir="/x/jobs/bbbb2222", agent_id="agent:bbbb2222",
                            project="lively", cwd="/repo/lively", model=None, session_key=None)
    seen = await mounts.project_last_seen(p, "lively")
    assert seen is not None  # ISO stamp: send() turns this into listener.live


async def test_reattach_recovers_identity_after_a_bounce(
    actions: Actions, tmp_path: Path
) -> None:
    """The whole point: in-memory cache empty (the bounce), header present, so the identity
    comes back without the agent doing anything, and the session key is re-bound."""
    from src import mcp_server as srv

    job_dir = str(tmp_path / "jobs" / "tst00001")  # .../jobs/<id>: the anchor _job_id parses
    expected = resolve_identity(cwd=str(tmp_path / "demo"), job_dir=job_dir)
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id=expected.agent_id,
                            project=expected.project, cwd=str(tmp_path / "demo"),
                            model=None, session_key="sid:old")
    srv._agents.pop("sid:fresh", None)  # the bounce: nothing hot
    ident = await srv._reattach(actions.pool, "sid:fresh", job_dir)
    assert ident is not None
    assert ident.agent_id == expected.agent_id == "agent:tst00001"  # same actor, not a fork
    assert srv._agents.get("sid:fresh") is ident                    # re-cached hot
    rec = await mounts.find_mount(actions.pool, job_dir=job_dir)
    assert rec is not None and rec.agent_id == expected.agent_id
    srv._agents.pop("sid:fresh", None)  # leave no global residue for other tests


async def test_reattach_honors_a_bound_seat(
    actions: Actions, tmp_path: Path, caplog: pytest.LogCaptureFixture,
) -> None:
    """The flap mechanism: a silent reconnect re-derived identity from the
    bound row's transcript and stomped a claimed seat back to its session hash, and writes
    landed on an anonymous duplicate. A row whose agent is a FOREIGN lineage is a binding:
    honored."""
    from src import mcp_server as srv

    job_dir = str(tmp_path / "jobs" / "c9b710cb")  # the session's own dir...
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:0806072e",
                            project="sibling-two", cwd=str(tmp_path / "d"),
                            model=None, session_key="sid:old")  # ...bound to the SEAT
    srv._agents.pop("sid:re", None)
    import logging

    with caplog.at_level(logging.INFO, logger="osiris.mcp"):
        ident = await srv._reattach(actions.pool, "sid:re", job_dir)
    assert ident is not None and ident.agent_id == "agent:0806072e"  # the seat, not the raw dir
    # the re-adopt is lapped: one line, the steps, the agent, and no path
    lines = [r.getMessage() for r in caplog.records if "reattach phases:" in r.getMessage()]
    assert len(lines) == 1 and lines[0].endswith("[agent=agent:0806072e]")
    for lap in ("find_mount_and_rescue", "identity_reading", "register_agent_tail", "save_mount"):
        assert f"{lap}=" in lines[0]
    assert str(tmp_path) not in lines[0]
    rec = await mounts.find_mount(actions.pool, job_dir=job_dir)
    assert rec is not None and rec.agent_id == "agent:0806072e"      # binding survives
    srv._agents.pop("sid:re", None)


async def test_reattach_resolves_project_from_the_seat_when_cwd_yields_none(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE EXACT LIVE SHAPE a real bounce hit: a deploy bounces the MCP server, the in-memory
    cache empties, the NEXT call is a cache-miss re-attach, not a fresh mount(), from a cwd
    that is structurally the bare office root. SEAT-FIRST RESOLUTION: the seat's own derived
    house wins, not the agent's own stamp, proven against
    the strongest case: the agent's OWN project stamp says 'seats' (the polluted shape) while
    a REAL seat binds it to house 'osiris'. Without seat-first resolution the re-attached
    identity, and therefore every orient() call riding it, would stay wrong or None even
    though the truth was one query away, via the seat, not the agent's own record."""
    from src import mcp_server as srv
    from src.orchestrator.seats import bind_holder, ensure_seat

    fake_root = tmp_path / ".osiris" / "seats"
    fake_root.mkdir(parents=True)
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(fake_root))

    agent = await actions.create_or_find_object("Agent", "agent:ffff6666", "test")
    await actions.assert_property(agent, "project", "seats", "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")
    seat = await ensure_seat(actions, house="osiris", handle="Reattachfirst", source="test")
    assert seat.get("error") is None
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id="agent:ffff6666",
                      source="test")
    job_dir = str(tmp_path / "jobs" / "ffff6666")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:ffff6666",
                            project="seats", cwd=str(fake_root), model=None,
                            session_key="sid:old")

    srv._agents.pop("sid:bounced", None)  # the bounce: nothing hot
    ident = await srv._reattach(actions.pool, "sid:bounced", job_dir)
    assert ident is not None and ident.project == "osiris"
    srv._agents.pop("sid:bounced", None)  # leave no global residue for other tests


# ═══ transcript self-restore: no row survives under this anchor (or
# its resume-bridge), but a REAL transcript proves the session actually ran before, so
# _reattach restores rather than bouncing [unknown-anchor . TERMINAL] ═══


async def test_reattach_self_restores_from_a_real_transcript_when_no_row_survives(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exact live shape this test exists for: a session genuinely ran before (a real
    transcript proves it) but its agent_mounts row is gone: session_end's own release, a
    daemon re-adopt, an evicted row. No prior MountRecord exists at all (unlike the bounce
    tests above, which all start from a saved row), so restore must derive identity FROM
    SCRATCH, off the transcript's own cwd, and mint a fresh row for this exact job_dir."""
    from src import mcp_server as srv

    job_dir = str(tmp_path / "jobs" / "restore1")
    restored_cwd = str(tmp_path / "demo")
    monkeypatch.setattr(
        "src.ingest.sessions.cwd_of_transcript", _async_const(restored_cwd))

    assert await mounts.find_mount(actions.pool, job_dir=job_dir) is None  # nothing yet
    srv._agents.pop("sid:restored", None)
    ident = await srv._reattach(actions.pool, "sid:restored", job_dir)
    assert ident is not None
    assert ident.agent_id == "agent:restore1"  # derived fresh off job_dir, not "" (the sentinel)
    rec = await mounts.find_mount(actions.pool, job_dir=job_dir)
    assert rec is not None and rec.agent_id == ident.agent_id and rec.cwd == restored_cwd
    srv._agents.pop("sid:restored", None)
    # a genuinely NEW project (no prior works_in activity from
    # anyone) is the ordinary, correct case: never flagged as an unattributed revisit
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM objects o WHERE o.type='Thread' "
        "AND EXISTS (SELECT 1 FROM current_assertions a WHERE a.object_id=o.id "
        "AND a.name='summary' AND a.value #>> '{}' LIKE 'UNATTRIBUTED REVISIT%')") == 0


async def test_reattach_self_restore_flags_an_unattributed_revisit_to_a_known_project(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Revisit determinism (dated 2026-09-11): the exact gap this test pins down.
    A self-restore has no prior binding at
    all (rec.agent_id=="", nothing ties this transcript-proven session to any known
    lineage) and used to mint unconditionally; when it lands at a project that ALREADY
    carries `works_in` activity from some OTHER, unrelated lineage, it must open a loud
    obligation Thread naming the unattributed revisit instead of minting silently. Never
    refuses the mint itself: the fresh identity still lands, exactly as before."""
    from src import mcp_server as srv

    other = await actions.create_or_find_object("Agent", "agent:otherlineage", "test")
    proj = await actions.create_or_find_object("SoftwareProject", "repo:demo2", "test")
    await actions.create_link(other, proj, "works_in", "test", datetime.now(UTC), 0.9,
                              evidence_class="self_declared")

    job_dir = str(tmp_path / "jobs" / "restore2")
    restored_cwd = str(tmp_path / "demo2")
    monkeypatch.setattr(
        "src.ingest.sessions.cwd_of_transcript", _async_const(restored_cwd))

    srv._agents.pop("sid:restored2", None)
    ident = await srv._reattach(actions.pool, "sid:restored2", job_dir)
    assert ident is not None
    assert ident.agent_id == "agent:restore2"  # the fresh identity still mints, unblocked

    flagged = await actions.pool.fetchval(
        "SELECT count(*) FROM objects o WHERE o.type='Thread' "
        "AND EXISTS (SELECT 1 FROM current_assertions a WHERE a.object_id=o.id "
        "AND a.name='summary' AND a.value #>> '{}' LIKE 'UNATTRIBUTED REVISIT%')")
    assert flagged == 1
    kind = await actions.pool.fetchval(
        "SELECT a.value #>> '{}' FROM objects o "
        "JOIN current_assertions a ON a.object_id=o.id AND a.name='kind' "
        "WHERE o.type='Thread' AND EXISTS (SELECT 1 FROM current_assertions s "
        "WHERE s.object_id=o.id AND s.name='summary' "
        "AND s.value #>> '{}' LIKE 'UNATTRIBUTED REVISIT%')")
    assert kind == "obligation"
    srv._agents.pop("sid:restored2", None)


async def test_unattributed_revisit_names_the_lowest_sorting_other_agent_and_updates_in_place(
    actions: Actions,
) -> None:
    """The obligation names one other agent already working in the project. Without an
    ORDER BY the choice was whatever the planner returned first, so the text could vary and
    mint a sibling; now it is the lowest-sorting canonical, and if a lower one appears later
    the same obligation is corrected in place."""
    from src.orchestrator.agents import _flag_unattributed_revisit

    proj = await actions.create_or_find_object("SoftwareProject", "repo:revisitdemo", "test")
    for canon in ("agent:zzz-visitor", "agent:mmm-visitor"):  # inserted in reverse sort order
        other = await actions.create_or_find_object("Agent", canon, "test")
        await actions.create_link(other, proj, "works_in", "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")

    async def _flags() -> list[str]:
        rows = await actions.pool.fetch(
            "SELECT COALESCE("
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "  AND a.name='corrected_summary' ORDER BY a.confidence DESC, a.observed_at DESC "
            "  LIMIT 1),"
            " (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "  AND a.name='summary' ORDER BY a.confidence DESC, a.observed_at DESC LIMIT 1)"
            ") AS text FROM objects o WHERE o.type='Thread' "
            "AND EXISTS (SELECT 1 FROM current_assertions s WHERE s.object_id=o.id "
            "  AND s.name='summary' AND s.value #>> '{}' LIKE 'UNATTRIBUTED REVISIT%' "
            "  AND s.value #>> '{}' LIKE '%agent:fresh%') "
            "AND (SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=o.id "
            "  AND a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC LIMIT 1) "
            "  = 'open'")
        return [r["text"] for r in rows]

    await _flag_unattributed_revisit(
        actions, base="agent:fresh", project="revisitdemo", src="test", now=datetime.now(UTC))
    (first,) = await _flags()
    assert "agent:mmm-visitor" in first and "agent:zzz-visitor" not in first

    lower = await actions.create_or_find_object("Agent", "agent:aaa-visitor", "test")
    await actions.create_link(lower, proj, "works_in", "test", datetime.now(UTC), 0.9,
                              evidence_class="self_declared")
    await _flag_unattributed_revisit(
        actions, base="agent:fresh", project="revisitdemo", src="test", now=datetime.now(UTC))
    (second,) = await _flags()  # still exactly one open obligation
    assert "agent:aaa-visitor" in second


async def test_reattach_stays_none_when_no_transcript_exists_to_restore_from(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The negative control: no row, no bridge, AND no real transcript, genuinely never
    mounted. Must stay None (the correct [unknown-anchor . TERMINAL] bounce), never invent
    an identity from nothing."""
    from src import mcp_server as srv

    monkeypatch.setattr(
        "src.ingest.sessions.cwd_of_transcript", _async_const(None))

    job_dir = str(tmp_path / "jobs" / "nevermnt")
    srv._agents.pop("sid:nomatch", None)
    ident = await srv._reattach(actions.pool, "sid:nomatch", job_dir)
    assert ident is None
    assert await mounts.find_mount(actions.pool, job_dir=job_dir) is None  # nothing minted


async def test_mount_tool_honors_a_bound_seat(actions: Actions, tmp_path: Path) -> None:
    """The explicit-mount leg of the binding: an explicit re-mount hint tells a minted
    heir 're-mount with THIS anchor', and automount left that very row BOUND to the heir's
    seat. mount() re-derived from the anchor's basename, minted a duplicate hash identity
    over the living heir, and stomped the binding (dated 2026-07-10)."""
    from src import mcp_server as srv

    job_dir = str(tmp_path / "jobs" / "c7540517")  # the session's own anchor...
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:ad1a1cb0-xvii",
                            project="osiris", cwd=str(tmp_path / "o"), model=None,
                            session_key="whisper:c7540517")  # ...bound to the SEAT at a mint
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "o"), job_dir=job_dir)
        assert out["agent"] == "agent:ad1a1cb0-xvii"  # the heir, never a duplicate hash identity
        rec = await mounts.find_mount(actions.pool, job_dir=job_dir)
        assert rec is not None and rec.agent_id == "agent:ad1a1cb0-xvii"  # binding survives
    finally:
        srv._pool = saved_pool


async def test_mount_surfaces_held_work_for_the_project(
    actions: Actions, tmp_path: Path,
) -> None:
    """A narrowed follow-up: held work is surfaced ONCE, at mount
    time, not on every orient() call (same reasoning as declining the drift-check wiring),
    so a fresh session immediately learns another branch already
    holds files it might be about to touch."""
    from src import mcp_server as srv

    await open_thread(
        actions, "held: batch the props read", repo="heldmountproj", kind="obligation",
        branch="worker-batchtable", files_touched=["src/orchestrator/compositions.py"])
    office = tmp_path / "o"
    office.mkdir()
    (office / ".osiris").write_text('project = "heldmountproj"\n')
    job_dir = str(tmp_path / "jobs" / "heldmount01")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:heldmounter",
                            project="heldmountproj", cwd=str(office), model=None,
                            session_key="k:heldmount")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(office), job_dir=job_dir, want_held_work=True)
    finally:
        srv._pool = saved_pool
    assert "held_work" in out
    assert out["held_work"][0]["branch"] == "worker-batchtable"


async def test_mount_omits_held_work_when_the_project_has_none(
    actions: Actions, tmp_path: Path,
) -> None:
    from src import mcp_server as srv

    office = tmp_path / "o"
    office.mkdir()
    (office / ".osiris").write_text('project = "noheldworkproj"\n')
    job_dir = str(tmp_path / "jobs" / "noheldwork01")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:noheldwork",
                            project="noheldworkproj", cwd=str(office), model=None,
                            session_key="k:noheldwork")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(office), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert "held_work" not in out


async def test_mount_tool_welcomes_an_unbound_fresh_session(
    actions: Actions, tmp_path: Path,
) -> None:
    """A FRESH anchor, no registry row, no seat binding, must mount, never crash. A
    conditional local re-import of _generation shadowed the module-level name for ALL of
    mount(), so every unbound session (each anonymous agent, each fresh child of the
    rollout) died at the sibs filter with UnboundLocalError while every BOUND agent
    mounted fine: a gap in test coverage until it was found and fixed on 2026-07-16."""
    from src import mcp_server as srv

    job_dir = str(tmp_path / "jobs" / "f4e5b007")   # nobody has ever seen this anchor
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "fresh-repo"), job_dir=job_dir)
        assert out["agent"].startswith("agent:")     # mounted, resolved, alive
    finally:
        srv._pool = saved_pool


async def test_mount_reports_model_unresolved_as_a_named_state(
    actions: Actions, tmp_path: Path,
) -> None:
    """No transcript anywhere for this anchor and no
    self-report: the receipt must say so in its OWN key, never fill `model` with a
    string ("unknown") a reader could mistake for real data."""
    from src import mcp_server as srv

    job_dir = str(tmp_path / "jobs" / "0b5e1e5d")   # no transcript exists for this anchor
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "unresolved-repo"), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert out.get("model_unresolved") == "model unresolved. Pass model= explicitly."
    assert "model" not in out


async def test_mount_uses_transcript_path_when_the_job_dir_search_fails(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE BRIDGE-FORK CASE, through the real
    mount() tool end to end: job_dir names an anchor whose transcript search finds
    nothing, but transcript_path (hook-stamped, previously captured and never consulted)
    names the real file, so the receipt must resolve the model from it."""
    from src import mcp_server as srv

    sid = "0b5e1e5d"
    job_dir = str(tmp_path / "jobs" / sid)   # this job_dir's own search finds nothing,
    # no ~/.claude/projects fixture exists for it in this test's tmp_path
    real = tmp_path / "elsewhere" / f"{sid}-session-uuid.jsonl"
    real.parent.mkdir(parents=True, exist_ok=True)
    real.write_text('{"type": "assistant", '
                    '"timestamp": "2026-08-17T00:00:00+00:00", '
                    '"message": {"model": "claude-opus-5", "usage": {}}}\n')
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "bridge-fork-repo"), job_dir=job_dir,
                              transcript_path=str(real))
    finally:
        srv._pool = saved_pool
    assert out.get("model") == "claude-opus-5"
    assert "model_unresolved" not in out


async def test_mount_never_mints_a_genuine_visitor(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE VISITOR GATE, ported from
    automount(). A resolved anchor (a real job_dir) that matches NO
    lineage (no bound row, no fork, no view, no ledger, no bridge, no office) must get a
    registry row and NOTHING ELSE: no Agent object minted, ever, however many times the
    same unknown caller re-fires. Before this gate, register_agent ran unconditionally and
    minted a hash-derived duplicate for every such arrival, a silent-mint gap."""
    from src import mcp_server as srv

    job_dir = str(tmp_path / "jobs" / "9a9a9a9a")   # nobody has ever seen this anchor
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "stranger-repo"), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert "visitor" in out                # the receipt SAYS which state this is
    assert "error" not in out              # never a refusal: a real anchor, just unmatched
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='Agent' AND canonical=$1",
        out["agent"]) == 0
    # a registry row still lands, bookkeeping, not identity
    rec = await mounts.find_mount(actions.pool, job_dir=job_dir)
    assert rec is not None and rec.agent_id == out["agent"]


async def test_mount_stays_a_visitor_on_repeat_visits_never_oscillating(
    actions: Actions, tmp_path: Path,
) -> None:
    """A second mount() call at the SAME anchor (an MCP reconnect) now finds a `bound` row
    from the first visit. The gate must still refuse to mint (the SQL existence check
    finds no Agent object either, same as the first call), not treat the row's mere
    existence as a life. This is exactly the row-only-stranger class automount()'s own
    comment names."""
    from src import mcp_server as srv

    job_dir = str(tmp_path / "jobs" / "b0b0b0b0")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        first = await srv.mount(cwd=str(tmp_path / "stranger-repo"), job_dir=job_dir)
        second = await srv.mount(cwd=str(tmp_path / "stranger-repo"), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert "visitor" in first and "visitor" in second
    assert first["agent"] == second["agent"]
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='Agent' AND canonical=$1",
        first["agent"]) == 0


async def test_mount_recognizes_a_lived_lineage_via_an_existing_agent_object(
    actions: Actions, tmp_path: Path,
) -> None:
    """The OTHER half of the ported `lived` check (the SQL-existence branch, not the
    deliberate-foreign-binding branch already covered by
    test_mount_tool_honors_a_bound_seat): a bound row whose agent_id's OWN generation
    already has a real Agent object in the graph is a lived lineage re-mounting at its own
    anchor, register_agent must still fire (idempotently), never fall through to the
    visitor gate."""
    from src import mcp_server as srv
    from src.orchestrator.agents import register_agent, resolve_identity

    job_dir = str(tmp_path / "jobs" / "c0c0c0c0")
    ident = resolve_identity(cwd=str(tmp_path / "lived-repo"), job_dir=job_dir)
    await register_agent(actions, ident, actor="analyst:operator")   # the FIRST, real mint
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id=ident.agent_id,
                            project=ident.project, cwd=str(tmp_path / "lived-repo"),
                            model=None, session_key="k:lived")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "lived-repo"), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert "visitor" not in out
    assert out["agent"] == ident.agent_id
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='Agent' AND canonical=$1",
        ident.agent_id) == 1


async def test_mount_refuses_a_truly_unresolvable_arrival_loudly(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE THIRD STATE: distinct from a visitor, no job_dir, no ctx
    header, no locatable transcript, no fallback_seed at all leaves resolve_identity with
    nothing to anchor on (`resolved=False`). Before this gate that silently minted a
    hash-derived `agent:unknown...` id anyway; now it refuses loudly, same shape as the
    IDENTITY CONFLICT refusal, and writes nothing."""
    from src import mcp_server as srv

    saved_pool = srv._pool
    srv._pool = actions.pool
    monkeypatch.setattr(srv, "_conn_key", lambda ctx: None)   # no connection key either
    try:
        out = await srv.mount(cwd="/nonexistent/nowhere-office")
    finally:
        srv._pool = saved_pool
    assert out["error"] == "unresolvable identity: mount refused"
    assert "note" in out
    assert "agent" not in out


async def test_mount_wires_view_seat_and_adopts_the_soul_it_shows(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """mount() the tool never had automount()'s tab-view
    resolution: a caller with no re-mount hint (any vendor-neutral walk-in) minted a clone
    here where a hinted Claude session would have adopted. `handshake.view_seat` already does
    this correctly (tested on its own in test_handshake.py); this proves mount() now
    CALLS it, with the same args automount() does, and adopts its result. No second
    implementation."""
    from src import mcp_server as srv
    from src.orchestrator import handshake

    seen: dict[str, object] = {}

    async def _fake_view_seat(actions_arg, *, transcript_path, session_id, jobs_home=None):
        seen["transcript_path"] = transcript_path
        seen["session_id"] = session_id
        return "agent:the-viewed-identity"

    monkeypatch.setattr(handshake, "fork_seat", lambda *a, **k: _none())
    monkeypatch.setattr(handshake, "view_seat", _fake_view_seat)
    job_dir = str(tmp_path / "jobs" / "ab12cd34")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "o"), job_dir=job_dir,
                              transcript_path="/w/other-session.jsonl")
    finally:
        srv._pool = saved_pool
    assert out["agent"] == "agent:the-viewed-identity"
    assert seen["transcript_path"] == "/w/other-session.jsonl"
    assert seen["session_id"] == "ab12cd34"
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='Agent' AND canonical='agent:ab12cd34'") == 0


async def test_mount_skips_view_seat_without_a_transcript_path(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A caller with no transcript_path (the hook did not stamp one, nothing to view) must
    never call view_seat at all, exactly as automount() only tries it `if transcript_path`."""
    from src import mcp_server as srv
    from src.orchestrator import handshake

    called = {"view": False}

    async def _fake_view_seat(*a, **k):
        called["view"] = True
        return None

    monkeypatch.setattr(handshake, "fork_seat", lambda *a, **k: _none())
    monkeypatch.setattr(handshake, "view_seat", _fake_view_seat)
    job_dir = str(tmp_path / "jobs" / "cd34ef56")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "o"), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert not called["view"]
    assert out["agent"].startswith("agent:")


async def test_mount_wires_bridged_seat_after_view_and_ledger_fail(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The bridge is the LAST resolution step before the office deed: tried only once
    fork, view, and the session ledger have all come up empty, same fallthrough order as
    automount()."""
    from src import mcp_server as srv
    from src.orchestrator import handshake

    seen: dict[str, object] = {}

    async def _fake_bridged_seat(actions_arg, *, bridge_session_id):
        seen["bridge_session_id"] = bridge_session_id
        return "agent:the-bridged-identity"

    monkeypatch.setattr(handshake, "fork_seat", lambda *a, **k: _none())
    monkeypatch.setattr(handshake, "ledger_seat", lambda *a, **k: _none())
    monkeypatch.setattr(handshake, "bridged_seat", _fake_bridged_seat)
    job_dir = str(tmp_path / "jobs" / "ef56ab78")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "o"), job_dir=job_dir,
                              bridge_session_id="bridge-xyz")
    finally:
        srv._pool = saved_pool
    assert out["agent"] == "agent:the-bridged-identity"
    assert seen["bridge_session_id"] == "bridge-xyz"


async def test_mount_confesses_bridge_ambiguity_and_falls_through_never_refuses(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Same fail-open shape as automount(): an ambiguous bridge id is
    CONFESSED in the payload, never guessed away and never a hard mount refusal. The
    session still mounts, degraded to the next resolution step."""
    from src import mcp_server as srv
    from src.orchestrator import handshake

    async def _raising_bridged_seat(actions_arg, *, bridge_session_id):
        raise handshake.BridgeAmbiguity(f"bridge id {bridge_session_id!r} names 2 lineages")

    monkeypatch.setattr(handshake, "fork_seat", lambda *a, **k: _none())
    monkeypatch.setattr(handshake, "ledger_seat", lambda *a, **k: _none())
    monkeypatch.setattr(handshake, "bridged_seat", _raising_bridged_seat)
    job_dir = str(tmp_path / "jobs" / "ab78cd90")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "o"), job_dir=job_dir,
                              bridge_session_id="bridge-ambig")
    finally:
        srv._pool = saved_pool
    assert "error" not in out                       # never a refusal
    assert "2 lineages" in out["bridge_ambiguity"]
    assert out["agent"].startswith("agent:")         # still mounted


async def _none(*_a: object, **_k: object) -> None:
    return None


async def test_mount_confesses_a_broken_osiris_pin(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE COULD-NOT-READ BANNER: a
    `.osiris` file that exists but fails to parse must surface a loud, actionable
    confession, not silently look identical to a directory that was never pinned at
    all. `project` still resolves (basename fallback, unbroken); orient() gets the SAME
    confession from the SAME AgentIdentity, proven here on the same mounted session."""
    from src import mcp_server as srv

    repo = tmp_path / "redmonth"
    repo.mkdir()
    (repo / ".osiris").write_text('project: "redmonth"\n')  # the real colon malformation
    job_dir = str(tmp_path / "jobs" / "brokenpin01")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(repo), job_dir=job_dir)
        assert out["project"] == "redmonth"                  # basename fallback, unbroken
        warn = out.get("project_pin_error")
        assert warn is not None, f"mount() never confessed the broken pin: {out}"
        assert str(repo / ".osiris") in warn and "TOMLDecodeError" in warn

        # orient() carries the SAME confession off the SAME mounted identity: re-attached
        # by job_dir (ctx=None in a test has no connection key of its own to cache under,
        # exactly like a bounced server; session_anchor is the durable re-attach hint)
        oriented = await srv.orient(session_anchor=job_dir)
        owarn = oriented.get("project_pin_error")
        assert owarn is not None, f"orient() never confessed the broken pin: {oriented}"
        assert str(repo / ".osiris") in owarn
    finally:
        srv._pool = saved_pool


async def test_mount_preserves_a_declared_pin_across_the_recollection_override(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The stale-recollection guard corrects `cwd` to the registry's own
    address for transcript-addressing purposes, correctly, since the harness's own transcript
    location is the ground truth for where a session actually lives. But it used to also
    silently discard whatever project pin sat at the DECLARED cwd, letting the CORRECTED
    cwd's own (often unpinned) directory win identity resolution instead. A live case: a
    worker declared its own office (`.../seats/worker1`, pinned "osiris") from a session whose
    registry row remembered the bare seat-office container (unpinned). The container won,
    and the office's own declared pin vanished unread, one step from a basename phantom.
    `stale_recollection` is monkeypatched to fire (not fabricating real transcript JSONL
    files); its own evidence rule is separately proven by
    test_stale_recollection_trusts_the_transcripts_address in test_rebind.py. This test is
    about what mount() does with the verdict, not how the verdict is reached."""
    from src import mcp_server as srv

    office = tmp_path / "seats" / "worker1"
    office.mkdir(parents=True)
    (office / ".osiris").write_text('project = "osiris"\n')
    container = tmp_path / "seats"

    job_dir = str(tmp_path / "jobs" / "recollect01")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:recollect01",
                            project="seats", cwd=str(container), model=None,
                            session_key="sid:recollect01")
    monkeypatch.setattr(mounts, "stale_recollection", lambda *a, **k: True)
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(office), job_dir=job_dir, verbose=True)
        assert out["project"] == "osiris", (
            f"the declared office's own pin was discarded by the recollection override: {out}")
        note = out.get("cwd_corrected")
        assert note is not None, f"mount() never confessed the correction: {out}"
        assert note["declared"] == str(office) and note["kept"] == str(container)
        assert note.get("declared_pin_kept_for_identity") == "osiris"
    finally:
        srv._pool = saved_pool


async def test_mount_prefers_a_real_declared_office_over_a_bare_container_recollection(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A live repro, the still-open half of the same fix: mount(cwd='.../seats/worker1')
    from a session whose registry row remembered the BARE seat-office container came back
    cwd_corrected{kept: the container}. The correct, more-specific declared office was
    discarded in favor of the parent-of-every-seat, one step from a basename phantom
    (resolve_identity already refuses to invent one from "seats", but the location itself
    was still silently wrong). Now: when the declared cwd is a real, existing office and the
    registry's own "kept" value is exactly the bare container, the declared office wins
    outright. `cwd` is left untouched, and the receipt says so rather than asserting a
    correction that didn't happen."""
    from src import mcp_server as srv

    office = tmp_path / "seats" / "worker1"
    office.mkdir(parents=True)
    (office / ".osiris").write_text('project = "osiris"\n')
    container = tmp_path / "seats"
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(container))

    job_dir = str(tmp_path / "jobs" / "recollect02")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:recollect02",
                            project="seats", cwd=str(container), model=None,
                            session_key="sid:recollect02")
    monkeypatch.setattr(mounts, "stale_recollection", lambda *a, **k: True)
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(office), job_dir=job_dir, verbose=True)
        assert out["project"] == "osiris"
        note = out.get("cwd_corrected")
        assert note is not None, f"mount() must still confess it checked: {out}"
        assert note["declared"] == str(office)
        assert note["kept"] == str(office), (
            f"the bare container must never win over a real, existing declared office: {out}")
        assert "wins outright" in note["note"]
    finally:
        srv._pool = saved_pool


async def test_mount_confesses_honestly_when_neither_side_is_a_real_office(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other half of the same fix: when the declared cwd does NOT exist on disk either
    (so there is no real office to prefer) and the registry's own recollection IS the bare
    container, mount() still has to land somewhere for session bookkeeping (never
    a dead end), but the receipt must not assert the bare container is this session's home. A
    confident wrong answer is worse than an honest 'could not resolve'."""
    from src import mcp_server as srv

    container = tmp_path / "seats"
    container.mkdir(parents=True)
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(container))
    ghost = tmp_path / "seats" / "nowhere-real"  # never created

    job_dir = str(tmp_path / "jobs" / "recollect03")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:recollect03",
                            project="seats", cwd=str(container), model=None,
                            session_key="sid:recollect03")
    monkeypatch.setattr(mounts, "stale_recollection", lambda *a, **k: True)
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(ghost), job_dir=job_dir, verbose=True)
        note = out.get("cwd_corrected")
        assert note is not None
        assert note["declared"] == str(ghost) and note["kept"] == str(container)
        assert "not your home" in note["note"], (
            f"the bare-container fallback must confess, never assert a home: {out}")
    finally:
        srv._pool = saved_pool


async def test_mount_reports_a_valid_pin_that_never_sets_project_as_a_calm_state(
    actions: Actions, tmp_path: Path,
) -> None:
    """A boundary case, exercised through the real mount() tool: a VALID .osiris file that
    simply never declares `project` is a NO DECLARATION, never a couldn't-read.
    Unset is a VALID state, not an error: mount() first tries
    `self_heal_project_pin` (no seat held here, so it correctly declines) and then reports
    the calm `project_pin` state instead of the old alarm-shaped `project_pin_error`."""
    from src import mcp_server as srv

    heinrich = tmp_path / "heinrich"
    heinrich.mkdir()
    (heinrich / ".osiris").write_text('model = "claude-fable-5"\n')
    job_dir = str(tmp_path / "jobs" / "heinrich01")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(heinrich), job_dir=job_dir)
        assert out.get("project_pin_error") is None  # no longer an error
        pin = out.get("project_pin")
        assert pin is not None, f"mount() never reported the unset pin state: {out}"
        assert pin["state"] == "unset"
        assert "valid state, not an error" in pin["note"]
        assert "⚠" not in pin["note"]
    finally:
        srv._pool = saved_pool


async def test_mount_reports_no_osiris_pin_anywhere_as_a_calm_state(
    actions: Actions, tmp_path: Path,
) -> None:
    """The other case, exercised through mount(): genuinely nothing ever declared,
    the ordinary UNPINNED case. Same mechanism: unset is valid, and
    with no seat held self_heal_project_pin declines, so mount() reports the calm state."""
    from src import mcp_server as srv

    repo = tmp_path / "xxit"
    repo.mkdir()
    job_dir = str(tmp_path / "jobs" / "nopin01")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(repo), job_dir=job_dir)
        assert out["project"] == "xxit"  # basename fallback, unbroken
        assert out.get("project_pin_error") is None
        pin = out.get("project_pin")
        assert pin is not None, f"mount() never reported the unset pin state: {out}"
        assert pin["state"] == "unset"
        assert "xxit" in pin["note"]
    finally:
        srv._pool = saved_pool


async def test_mount_self_heals_project_pin_when_seat_signals_agree(
    actions: Actions, tmp_path: Path,
) -> None:
    """The write half of the self-heal mechanism, end to end through mount(): a held
    seat whose governs/works_in/anchor-basename all point at the same project gets that
    project written into its own pin on its own next mount, with no human review needed."""
    from src import mcp_server as srv
    from src.orchestrator.agents import claim_name
    from src.orchestrator.charter import set_charter

    office = tmp_path / "dealer-to-fb"
    office.mkdir()
    (office / ".osiris").write_text('model = "claude-sonnet-5"\n')
    await actions.create_or_find_object("SoftwareProject", "repo:dealer-to-fb", "test")
    job_dir = str(tmp_path / "jobs" / "heal01")

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        claimed = await claim_name(actions, "agent:heal01", "Heal01", source="test")
        await set_charter(actions, claimed["seat_id"], ["dealer-to-fb"], actor="agent:heal01")
        await actions.create_link(
            await actions.create_or_find_object("Agent", "agent:heal01", "agent:heal01"),
            await actions.create_or_find_object("SoftwareProject", "repo:dealer-to-fb", "test"),
            "works_in", "agent:heal01", datetime.now(UTC), 0.9)

        out = await srv.mount(cwd=str(office), job_dir=job_dir)
        pin = out.get("project_pin")
        assert pin is not None, f"mount() never reported the self-heal: {out}"
        assert pin["state"] == "self-healed"
        assert pin["project"] == "dealer-to-fb"
        assert 'project = "dealer-to-fb"' in (office / ".osiris").read_text()
    finally:
        srv._pool = saved_pool


async def test_retire_releases_the_seat(actions: Actions, tmp_path: Path) -> None:
    """The seat release: a retired agent kept a live durable mount after its
    farewell, so the fleet chrome and liveness counts read a retired agent as a live seat.
    retire() must drop the durable row (exact agent_id: a successor who overwrote the row
    is never touched); any later call re-mounts via the loud reanimation path."""
    from src import mcp_server as srv
    from src.orchestrator.agents import AgentIdentity

    class _Ctx:  # minimal fake connection ctx: _conn_key keys on request_context.session
        class request_context:  # noqa: N801
            request = None
            session = object()

    ctx = _Ctx()
    job_dir = str(tmp_path / "jobs" / "worker07")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:worker-vii",
                            project="workerproj", cwd=str(tmp_path), model=None, session_key=None)
    heir_dir = str(tmp_path / "jobs" / "worker08")  # the successor's seat must survive
    await mounts.save_mount(actions.pool, job_dir=heir_dir, agent_id="agent:worker-viii",
                            project="workerproj", cwd=str(tmp_path), model=None, session_key=None)
    saved_pool = srv._pool
    srv._pool = actions.pool
    srv._agents[srv._conn_key(ctx)] = AgentIdentity(
        agent_id="agent:worker-vii", session="worker07", project="workerproj",
        model=None, cwd=None)
    try:
        out = await srv.retire(reason="farewell", ctx=ctx)
    finally:
        srv._pool = saved_pool
        srv._agents.pop(srv._conn_key(ctx), None)
    assert out["retired"] == "agent:worker-vii" and out["seats_released"] == 1
    assert await mounts.find_mount(actions.pool, job_dir=job_dir) is None
    heir = await mounts.find_mount(actions.pool, job_dir=heir_dir)
    assert heir is not None and heir.agent_id == "agent:worker-viii"


async def test_retire_preflight_refuses_while_duties_name_you(
    actions: Actions, tmp_path: Path
) -> None:
    """Task #48: the leftovers speak BEFORE the death, the old shape stamped retired=true
    first and listed the pile in the receipt, when the one mind with standing had already
    lost its seat. An open thread naming the dying lineage as owner makes the first
    retire() refuse with the list and stamp NOTHING; acknowledge_leftovers=True is the
    deliberate bequest and proceeds."""
    from datetime import UTC
    from datetime import datetime as dt

    from src import mcp_server as srv
    from src.orchestrator.agents import AgentIdentity

    class _Ctx:
        class request_context:  # noqa: N801
            request = None
            session = object()

    ctx = _Ctx()
    job_dir = str(tmp_path / "jobs" / "moriturus")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:aaaa4d1e-ii",
                            project="p", cwd=str(tmp_path), model=None, session_key=None)
    th = await actions.create_or_find_object("Thread", "thread:owed-duty", "agent:aaaa4d1e-ii")
    now = dt.now(UTC)
    for n, v in (("summary", "the unhanded duty"), ("status", "open"),
                 ("owner", "agent:aaaa4d1e-ii")):
        await actions.assert_property(th, n, v, "agent:aaaa4d1e-ii", now, 0.9,
                                      evidence_class="self_declared")
    saved_pool = srv._pool
    srv._pool = actions.pool
    srv._agents[srv._conn_key(ctx)] = AgentIdentity(
        agent_id="agent:aaaa4d1e-ii", session="moriturus", project="p",
        model=None, cwd=None)
    try:
        first = await srv.retire(reason="farewell", ctx=ctx)
        assert first["retired"] is None and "preflight" in first
        assert [t["summary"] for t in first["yours"]] == ["the unhanded duty"]
        # NOTHING stamped, the seat stands
        assert await actions.pool.fetchval(
            "SELECT value #>> '{}' FROM current_assertions a "
            "JOIN objects o ON o.id=a.object_id "
            "WHERE o.canonical='agent:aaaa4d1e-ii' AND a.name='retired'") is None
        assert await mounts.find_mount(actions.pool, job_dir=job_dir) is not None
        # the deliberate bequest proceeds
        srv._agents[srv._conn_key(ctx)] = AgentIdentity(
            agent_id="agent:aaaa4d1e-ii", session="moriturus", project="p",
            model=None, cwd=None)
        second = await srv.retire(reason="farewell", acknowledge_leftovers=True, ctx=ctx)
    finally:
        srv._pool = saved_pool
        srv._agents.pop(srv._conn_key(ctx), None)
    assert second["retired"] == "agent:aaaa4d1e-ii"
    assert await mounts.find_mount(actions.pool, job_dir=job_dir) is None


def test_evict_stale_minds_purges_the_dead_ancestor() -> None:
    """A compaction kills the mind but not the MCP connection: the conn-keyed hot cache kept
    answering as the dead ancestor minutes after the whisper minted the heir. A mint evicts
    every cached identity wearing the ancestor; bystanders stay."""
    from src import mcp_server as srv

    saved, saved_touch = dict(srv._agents), dict(srv._agents_touched)
    try:
        srv._agents.clear()
        srv._agents_touched.clear()
        srv._agents["sid:live"] = SimpleNamespace(agent_id="agent:x-xvi")  # type: ignore
        srv._agents["sid:other"] = SimpleNamespace(agent_id="agent:y")  # type: ignore
        srv._agents_touched.update({"sid:live": 1.0, "sid:other": 2.0})
        srv._evict_stale_minds("agent:x-xvi")
        assert "sid:live" not in srv._agents and "sid:live" not in srv._agents_touched
        assert "sid:other" in srv._agents  # bystanders untouched
        srv._evict_stale_minds(None)  # no mint rode the whisper → no-op
        assert "sid:other" in srv._agents
    finally:
        srv._agents.clear()
        srv._agents.update(saved)
        srv._agents_touched.clear()
        srv._agents_touched.update(saved_touch)


async def test_reattach_without_a_hint_stays_none(actions: Actions) -> None:
    from src import mcp_server as srv

    assert await srv._reattach(actions.pool, "sid:x", None) is None
    assert await srv._reattach(actions.pool, "sid:x", "/never/mounted/jobs/zzzz9999") is None


def test_conn_key_and_job_hint_read_the_headers() -> None:
    from src import mcp_server as srv

    def _ctx(headers: dict[str, str]) -> SimpleNamespace:
        req = SimpleNamespace(headers=headers)
        return SimpleNamespace(request_context=SimpleNamespace(request=req, session=object()))

    ctx = _ctx({"mcp-session-id": "abc123", "x-osiris-job": "/h/.claude/jobs/ad1a1cb0"})
    assert srv._conn_key(ctx) == "sid:abc123"          # the protocol session id wins
    assert srv._job_hint(ctx) == "/h/.claude/jobs/ad1a1cb0"
    # no session header → the object-id fallback, PREFIXED (keyspaces can't collide)
    key = srv._conn_key(_ctx({}))
    assert key is not None and key.startswith("obj:")
    # an unexpanded client variable is no hint at all
    assert srv._job_hint(_ctx({"x-osiris-job": "${CLAUDE_JOB_DIR}"})) is None
    assert srv._job_hint(_ctx({"x-osiris-job": ""})) is None
    assert srv._conn_key(None) is None and srv._job_hint(None) is None


def test_prune_agents_drops_the_least_recently_used() -> None:
    from src import mcp_server as srv

    saved, saved_touch = dict(srv._agents), dict(srv._agents_touched)
    try:
        srv._agents.clear()
        srv._agents_touched.clear()
        for i in range(10):
            srv._agents[f"sid:{i}"] = SimpleNamespace(agent_id=f"agent:{i}")  # type: ignore
            srv._agents_touched[f"sid:{i}"] = float(i)
        srv._prune_agents(cap=8)  # over cap → drop down to cap//2, oldest first
        assert len(srv._agents) == 4
        assert set(srv._agents) == {"sid:6", "sid:7", "sid:8", "sid:9"}
        srv._prune_agents(cap=8)  # under cap → untouched
        assert len(srv._agents) == 4
    finally:
        srv._agents.clear()
        srv._agents.update(saved)
        srv._agents_touched.clear()
        srv._agents_touched.update(saved_touch)


def test_prune_seam_rows_drops_the_least_recently_written() -> None:
    from src import mcp_server as srv

    saved = dict(srv._seam_rows)
    try:
        srv._seam_rows.clear()
        for i in range(10):
            srv._seam_rows[f"agent:{i}"] = (float(i), f"/job/{i}", None, None)
        srv._prune_seam_rows(cap=8)  # over cap → drop down to cap//2, oldest first
        assert len(srv._seam_rows) == 4
        assert set(srv._seam_rows) == {"agent:6", "agent:7", "agent:8", "agent:9"}
        srv._prune_seam_rows(cap=8)  # under cap → untouched
        assert len(srv._seam_rows) == 4
    finally:
        srv._seam_rows.clear()
        srv._seam_rows.update(saved)


def test_prune_seam_pcts_drops_the_stalest_mtime() -> None:
    from src import mcp_server as srv

    saved = dict(srv._seam_pcts)
    try:
        srv._seam_pcts.clear()
        for i in range(10):
            srv._seam_pcts[f"/job/{i}"] = (float(i), i * 10)
        srv._prune_seam_pcts(cap=8)  # over cap → drop down to cap//2, stalest mtime first
        assert len(srv._seam_pcts) == 4
        assert set(srv._seam_pcts) == {"/job/6", "/job/7", "/job/8", "/job/9"}
        srv._prune_seam_pcts(cap=8)  # under cap → untouched
        assert len(srv._seam_pcts) == 4
    finally:
        srv._seam_pcts.clear()
        srv._seam_pcts.update(saved)


async def test_save_mount_returns_the_previous_last_seen(actions: Actions) -> None:
    """The while-you-were-away anchor: first mount has no past (None); a re-mount returns the
    lineage's prior sign of life."""
    p = actions.pool
    prev = await mounts.save_mount(p, job_dir="/x/jobs/cccc3333", agent_id="agent:cccc3333",
                                   project="demo", cwd="/repo/demo", model=None,
                                   session_key=None)
    assert prev is None                       # first mount, no past
    prev2 = await mounts.save_mount(p, job_dir="/x/jobs/cccc3333", agent_id="agent:cccc3333",
                                    project="demo", cwd="/repo/demo", model=None,
                                    session_key=None)
    assert prev2 is not None                  # the re-entry sees the prior last_seen


async def test_save_mount_earns_the_pulse_only_on_a_real_alive_call(
    actions: Actions,
) -> None:
    """THE EARNED-PULSE COLUMN: `alive=True` (the default,
    an ordinary mount()/automount()) stamps `earned_pulse_at`; `alive=False` (the
    provisional seat) never does. First-earn only, a later greeting never
    re-stamps an already-earned pulse, and never revokes one either."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/ep0whisper", agent_id="agent:ep0whisper",
                            project="demo", cwd="/repo/demo", model=None, session_key=None,
                            alive=False)
    assert await p.fetchval(
        "SELECT earned_pulse_at FROM agent_mounts WHERE job_dir='/x/jobs/ep0whisper'") is None

    await mounts.save_mount(p, job_dir="/x/jobs/ep0live", agent_id="agent:ep0live",
                            project="demo", cwd="/repo/demo", model=None, session_key=None)
    earned = await p.fetchval(
        "SELECT earned_pulse_at FROM agent_mounts WHERE job_dir='/x/jobs/ep0live'")
    assert earned is not None

    # a later re-mount refreshes last_seen but never re-stamps the earn
    await mounts.save_mount(p, job_dir="/x/jobs/ep0live", agent_id="agent:ep0live",
                            project="demo", cwd="/repo/demo", model=None, session_key=None)
    still = await p.fetchval(
        "SELECT earned_pulse_at FROM agent_mounts WHERE job_dir='/x/jobs/ep0live'")
    assert still == earned

    # and a mere whispered re-greeting of the whisper row never grants what it hasn't earned
    await mounts.save_mount(p, job_dir="/x/jobs/ep0whisper", agent_id="agent:ep0whisper",
                            project="demo", cwd="/repo/demo", model=None, session_key=None,
                            alive=False)
    assert await p.fetchval(
        "SELECT earned_pulse_at FROM agent_mounts WHERE job_dir='/x/jobs/ep0whisper'") is None


async def test_while_away_names_the_face_wearers(actions: Actions) -> None:
    """A returning agent is told WHO acted in its project's name and how its threads moved.
    An empty mail count must never silently mean 'a stranger settled your conversations'."""
    from datetime import timedelta

    from src.orchestrator.mailbox import read_inbox, send_message

    p = actions.pool
    anchor = datetime.now(UTC) - timedelta(hours=8)
    # while the owner slept: a twin was woken (resume lane), SENT mail wearing the project's
    # face, and the counterparty's ask got leased+settled
    await p.execute("INSERT INTO agent_wakes (to_project, from_agent, message_id, mode) "
                    "VALUES ('sibling-one','agent:deceptor',NULL,'resume')")
    # send_message refuses a to_project nobody has ever mounted under;
    # alive=False registers 'sibling-one' as existing without a live pulse.
    await mounts.save_mount(p, job_dir="/test/seed/sibling-one",
                            agent_id="agent:seed-sibling-one", project="sibling-one",
                            cwd="/test", model=None, session_key=None, alive=False)
    ask = await send_message(p, from_agent="agent:deceptor", from_project="sibling-two",
                             to_project="sibling-one", body="image the 50k pair?")
    await read_inbox(p, "sibling-one", reader_agent="agent:twin")  # the twin leased it…
    await send_message(p, from_agent="agent:twin-99", from_project="sibling-one",
                       body="done, imaged, verdict recorded", reply_to=ask["id"])  # …and settled

    away = await mounts.while_away(p, "sibling-one", "agent:a8c15486", anchor)

    assert away is not None
    assert away["acted_in_your_name"] == ["agent:twin-99"]      # the face-wearer, named
    assert away["wakes"] == {"resume": 1}
    threads = {t["thread"]: t for t in away["threads"]}
    # the thread's LAST WORD is the twin's reply, sent wearing your face; the counterparty
    # hasn't read it yet, settled=False is the honest state ("answered for you, their side
    # pending"), and last_from names the hand that did it
    assert threads[ask["id"]]["last_from"] == "agent:twin-99"
    assert threads[ask["id"]]["between"] == "sibling-one → sibling-two"
    assert threads[ask["id"]]["settled"] is False
    # the owner itself is never listed as its own face-wearer
    away2 = await mounts.while_away(p, "sibling-one", "agent:twin-99", anchor)
    assert away2 is not None and away2["acted_in_your_name"] == []


async def test_while_away_is_quiet_when_nothing_happened(actions: Actions) -> None:
    away = await mounts.while_away(actions.pool, "ghost-town", "agent:x",
                                   datetime.now(UTC))
    assert away is None
    assert await mounts.while_away(actions.pool, "ghost-town", "agent:x", None) is None


async def test_fresh_session_anchors_on_the_project_lineage(actions: Actions) -> None:
    """A brand-new session id has no past of its own, exactly the case that must NOT wake
    blind: the fold anchor falls back to the PROJECT lineage's last sign of life (sibling-one's
    tab reopened as a fresh session while twins had settled its threads, and got no fold)."""
    p = actions.pool
    # an elder of the lineage, seen a while ago
    await mounts.save_mount(p, job_dir="/x/jobs/elder001", agent_id="agent:elder001",
                            project="sibling-one", cwd="/repo/sibling-one", model=None,
                            session_key=None)
    # the fresh session mounts: own prev is None…
    prev = await mounts.save_mount(p, job_dir="/x/jobs/fresh002", agent_id="agent:fresh002",
                                   project="sibling-one", cwd="/repo/sibling-one", model=None,
                                   session_key=None)
    assert prev is None
    # …but the lineage has a past, and the fallback finds it (excluding the fresh row itself)
    lineage_prev = await mounts.project_prev_seen(p, "sibling-one",
                                                  exclude_job_dir="/x/jobs/fresh002")
    assert lineage_prev is not None
    # a lineage with no elders stays quiet (no false anchor)
    assert await mounts.project_prev_seen(p, "ghost-town", exclude_job_dir="/x/y") is None
    assert await mounts.project_prev_seen(p, None, exclude_job_dir="/x/y") is None


def test_sane_job_dir_rejects_unexpanded_literals() -> None:
    """A live agent passed the literal `$CLAUDE_JOB_DIR` and it became a registry PRIMARY
    KEY, every agent making the same mistake would conflate into one row. Any `$` (braced
    or not) or non-absolute value is no anchor at all."""
    from src import mcp_server as srv

    assert srv._sane_job_dir("/home/x/.claude/jobs/ad1a1cb0") == "/home/x/.claude/jobs/ad1a1cb0"
    assert srv._sane_job_dir("$CLAUDE_JOB_DIR") is None          # the live poison, unbraced
    assert srv._sane_job_dir("${CLAUDE_JOB_DIR}") is None        # braced literal
    assert srv._sane_job_dir("relative/jobs/x") is None          # not a path
    assert srv._sane_job_dir("") is None and srv._sane_job_dir(None) is None


async def test_find_session_row_covers_both_lanes(actions: Actions) -> None:
    """THE ONE LOOKUP (task #33): (1) the anchor named for the sid, the
    whisper's derive scheme; (2) the session ledger (anchor_sid) for a window whose
    durable anchor wears another name; (3) an unknown sid resolves to nothing, and the
    MCP connection id in session_key never serves the lookup."""
    p = actions.pool
    # lane 1: jobs/<sid8>, session_key deliberately carries an UNRELATED conn id
    await actions.create_or_find_object("Agent", "agent:beadfeed", "test")
    await mounts.save_mount(p, job_dir="/x/jobs/beadfeed", agent_id="agent:beadfeed",
                            project="demo", cwd="/w", model=None,
                            session_key="sid:99887766554433221100aabbccddeeff")
    row = await mounts.find_session_row(p, "beadfeed-1111-2222-3333-444455556666")
    assert row is not None and row["agent_id"] == "agent:beadfeed"
    # lane 2: the ledger, an active Agent carries anchor_sid:<sid8>, its lineage's
    # freshest row answers although the anchor is named for the LINEAGE, not this sid
    oid = await actions.create_or_find_object("Agent", "agent:cafe0002-ii", "test")
    await actions.assert_property(oid, "anchor_sid:11223344",
                                  "11223344-aaaa-bbbb-cccc-ddddeeeeffff", "test",
                                  datetime.now(UTC), 0.9,
                                  evidence_class="direct_observation")
    await mounts.save_mount(p, job_dir="/x/jobs/cafe0002", agent_id="agent:cafe0002-ii",
                            project="demo", cwd="/w2", model=None, session_key=None)
    row2 = await mounts.find_session_row(p, "11223344-aaaa-bbbb-cccc-ddddeeeeffff")
    assert row2 is not None and row2["agent_id"] == "agent:cafe0002-ii"
    # (3) honesty about absence
    assert await mounts.find_session_row(p, "0dead000-none-anywhere") is None


async def test_find_session_row_lane_1_refuses_a_retired_or_dead_collision(
    actions: Actions,
) -> None:
    """ item 1: an 8-char sid prefix is not a strong key, two DIFFERENT job_dir
    paths can share the same trailing /jobs/<sid8> (different parent directories), and
    lane 1's own LIKE match has no way to tell them apart except last_seen. Before this
    fix, whichever row happened to be freshest (or NULL-sorted-first) won regardless of
    whether it still named anything real; compute_heartbeat then UPDATEs that row
    unconditionally. Here the FRESHER row names a RETIRED Agent, the fix must skip past
    it to the older, still-active one, never the reverse."""
    p = actions.pool
    now = datetime.now(UTC)
    retired_id = await actions.create_or_find_object("Agent", "agent:retired01", "test")
    await actions.set_status(retired_id, "retired", "test cleanup", "test")
    await mounts.save_mount(p, job_dir="/old-office/jobs/shareid8", agent_id="agent:retired01",
                            project="demo", cwd="/w", model=None, session_key=None)
    # the retired row is the FRESHER one (would win a bare ORDER BY last_seen DESC LIMIT 1)
    await p.execute("UPDATE agent_mounts SET last_seen=$1 WHERE job_dir=$2",
                    now, "/old-office/jobs/shareid8")

    await actions.create_or_find_object("Agent", "agent:liveone1", "test")
    await mounts.save_mount(p, job_dir="/new-office/jobs/shareid8", agent_id="agent:liveone1",
                            project="demo", cwd="/w2", model=None, session_key=None)
    await p.execute("UPDATE agent_mounts SET last_seen=$1 WHERE job_dir=$2",
                    now - timedelta(minutes=30), "/new-office/jobs/shareid8")

    row = await mounts.find_session_row(p, "shareid8-0000-4000-8000-000000000000")
    assert row is not None
    assert row["agent_id"] == "agent:liveone1", (
        "matched the retired agent's row despite it being fresher, the retirement "
        "predicate did not apply")

    # the SAME collision, but the other row is merely SUSPENDED (a released session, not
    # a retired agent), release_session_mounts' own epoch sentinel must be refused too.
    # SUSPENDED_AT is a REAL (ancient) timestamp, so it only risks winning against a row
    # whose own last_seen is still NULL (seated but not yet heartbeat-certified,
    # `alive=False`, see save_mount's own "a heartbeat must be earned" docstring):
    # NULLS LAST sorts any real timestamp, however old, ahead of a NULL one.
    await actions.create_or_find_object("Agent", "agent:deadone1", "test")
    await mounts.save_mount(p, job_dir="/dead-office/jobs/otherid8", agent_id="agent:deadone1",
                            project="demo", cwd="/w3", model=None, session_key=None)
    await mounts.release_session_mounts(
        p, job_dir="/dead-office/jobs/otherid8", session_id="otherid8-dead-dead-dead-000000000000")

    await actions.create_or_find_object("Agent", "agent:liveone2", "test")
    await mounts.save_mount(p, job_dir="/fresh-office/jobs/otherid8", agent_id="agent:liveone2",
                            project="demo", cwd="/w4", model=None, session_key=None,
                            alive=False)

    row2 = await mounts.find_session_row(p, "otherid8-0000-4000-8000-000000000000")
    assert row2 is not None
    assert row2["agent_id"] == "agent:liveone2", (
        "matched the suspended row despite NULLS LAST sorting it first: the "
        "SUSPENDED_AT exclusion did not apply")


async def test_find_session_row_lane_3_self_evident_derivation(actions: Actions) -> None:
    """A gap found on 2026-08-17: a `-p --resume` wake's mount row carries a
    job_dir keyed by the WAKE's own fresh job anchor, unrelated to the resumed
    transcript's own sid, even though that sid genuinely IS agent:02eaaa7a-iii's
    own generation-derived identity. Lane 1 misses (job_dir doesn't carry the transcript
    sid); lane 2 misses too, correctly, because record_session_anchor deliberately never
    writes an anchor_sid entry for a sid that already testifies to itself. Lane 3 closes it:
    the SAME self-evident derivation, performed by the reader instead of assumed unwritten
    by the writer."""
    p = actions.pool
    await actions.create_or_find_object("Agent", "agent:02eaaa7a-iii", "test")
    await mounts.save_mount(p, job_dir="/x/jobs/c8a22a05", agent_id="agent:02eaaa7a-iii",
                            project="rotten-apple", cwd="/w", model=None, session_key=None)
    row = await mounts.find_session_row(p, "02eaaa7a-ea67-4fac-a9fc-d9377c6f8474")
    assert row is not None and row["agent_id"] == "agent:02eaaa7a-iii"
    # a made-up sid that merely LOOKS like a base identity but never mounted anything
    # matches nothing real, lane 3 is a fallback, not a blank check
    assert await mounts.find_session_row(p, "deadbeef-0000-0000-0000-000000000000") is None


async def test_fleet_pulse_is_one_honest_glance(
    actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    """The orient fold: SAME WORD, SAME NUMBER (dated 2026-07-19): every figure
    comes from the shared authorities, so the pulse, the statusline, and the chrome desk
    can never disagree again. 'owed' is the desk page's red number; 'briefs' counts
    undismissed desk cards with the page's own fold.

    The spend segment is the BILLED-path case (spend_is_metered True): only there is the dollar
    figure a real debit worth showing. The subscription case, where it is notional and omitted,
    has its own test below."""
    from src.orchestrator.mailbox import send_message
    monkeypatch.setattr("src.ingest.providers.spend_is_metered", lambda s=None: True)

    p = actions.pool
    await mounts.save_mount(p, job_dir="/j/a", agent_id="agent:aaa", project="osiris",
                     cwd="/w/osiris", model=None, session_key="sid:a")
    await send_message(p, from_agent="agent:aaa", from_project="osiris",
                       to_project="operator", body="brief for the human")
    await p.execute("INSERT INTO agent_wakes (to_project, from_agent, message_id) "
                    "VALUES ('demo','agent:aaa',NULL)")
    # the price rides the pulse (task #26's last mile): an empty ledger reads $0.00 of
    # the default cap, the ceiling's own read, never a copy
    assert (await mounts.fleet_pulse(p)
            == "1 live · owed 0 · briefs 1 · wakes 1/h · $0.00/$10 day")

    # ...and an unpriced call is confessed BESIDE the number, never scored as zero
    await p.execute(
        "INSERT INTO llm_usage (purpose, model, cost_usd, ran_at) "
        "VALUES ('test', 'x', NULL, now())")
    assert (await mounts.fleet_pulse(p)).endswith("day ⚠1 unpriced")


async def test_fleet_pulse_OMITS_the_phantom_spend_on_a_subscription(
    actions: Actions, monkeypatch: pytest.MonkeyPatch) -> None:
    """On a subscription the ceiling's dollars are notional, not a small price, not a
    measurement at all, so the pulse shows NOTHING rather than a phantom '$X/$10' that reads as
    an over-budget stop. The dollar segment returns only when the
    inference is billed per call (spend_is_metered)."""
    monkeypatch.setattr("src.ingest.providers.spend_is_metered", lambda s=None: False)

    p = actions.pool
    await mounts.save_mount(p, job_dir="/j/a", agent_id="agent:aaa", project="osiris",
                     cwd="/w/osiris", model=None, session_key="sid:a")
    # a ledger full of notional cost must not surface a dollar segment on the subscription pulse
    await p.execute("INSERT INTO llm_usage (purpose, model, cost_usd, ran_at) "
                    "VALUES ('wake', 'x', 9.99, now())")
    pulse = await mounts.fleet_pulse(p)
    assert "$" not in pulse and "day" not in pulse, f"phantom spend leaked into: {pulse!r}"
    assert pulse.endswith("wakes 0/h")


async def test_live_claimed_sids_sees_other_clients_lineage_aware(actions: Actions) -> None:
    """The claimed-set the cwd-guess refuses: sids held by LIVE mounts on OTHER client
    sessions; an heir (agent:x-ii) claims its base handle; the caller's own claim excluded."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/j/a", agent_id="agent:cafe0001", project="osiris",
                     cwd="/w/osiris", model=None, session_key="sid:other")
    await mounts.save_mount(p, job_dir="/j/b", agent_id="agent:beef0002-ii", project="osiris",
                     cwd="/w/osiris", model=None, session_key="sid:heir")
    await mounts.save_mount(p, job_dir="/j/c", agent_id="agent:feed0003", project="osiris",
                     cwd="/w/osiris", model=None, session_key="sid:me")
    got = await mounts.live_claimed_sids(p, exclude_session_key="sid:me")
    assert got == {"cafe0001", "beef0002"}  # heir claims its base; my own claim excluded


async def test_live_co_agents_excludes_by_job_dir(actions: Actions) -> None:
    """automount()'s own exclusion shape: at startup an agent_id may not be resolved
    yet, so job_dir (always known) is what excludes the caller's own row."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/j/mine", agent_id="agent:me0001", project="proj",
                     cwd="/w", model=None, session_key=None)
    await mounts.save_mount(p, job_dir="/j/sib", agent_id="agent:sib0001", project="proj",
                     cwd="/w", model=None, session_key=None)
    got = await mounts.live_co_agents(p, project="proj", exclude_job_dir="/j/mine")
    assert [r["agent_id"] for r in got] == ["agent:sib0001"]


async def test_live_co_agents_excludes_by_lineage_not_just_exact_id(actions: Actions) -> None:
    """mount()/orient()'s own exclusion shape: every generation of MY OWN lineage is
    excluded, not just the exact agent_id I called with (a stale row under an older
    generation of myself is not a co-agent)."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/j/me-i", agent_id="agent:me0002", project="proj",
                     cwd="/w", model=None, session_key=None)
    await mounts.save_mount(p, job_dir="/j/me-ii", agent_id="agent:me0002-ii", project="proj",
                     cwd="/w", model=None, session_key=None)
    await mounts.save_mount(p, job_dir="/j/sib", agent_id="agent:sib0002", project="proj",
                     cwd="/w", model=None, session_key=None)
    got = await mounts.live_co_agents(p, project="proj", exclude_lineage_base="agent:me0002")
    assert [r["agent_id"] for r in got] == ["agent:sib0002"]


async def test_live_co_agents_returns_every_row_uncapped(actions: Actions) -> None:
    """NO built-in truncation (a real case where a bare LIMIT silently under-
    reported a live sibling): every caller decides its own display cap and can therefore
    say how many it dropped, instead of this shared query dropping them first."""
    p = actions.pool
    for i in range(10):
        await mounts.save_mount(
            p, job_dir=f"/j/s{i}", agent_id=f"agent:many{i:04d}", project="crowded",
            cwd="/w", model=None, session_key=None)
    got = await mounts.live_co_agents(p, project="crowded")
    assert len(got) == 10


async def test_live_co_agents_ignores_a_stale_row(actions: Actions) -> None:
    p = actions.pool
    await mounts.save_mount(p, job_dir="/j/stale", agent_id="agent:stale001", project="proj2",
                     cwd="/w", model=None, session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '1 hour' "
        "WHERE agent_id='agent:stale001'")
    got = await mounts.live_co_agents(p, project="proj2")
    assert got == []


async def test_retire_will_not_let_the_pile_LEAVE_QUIETLY(actions: Actions, tmp_path: Path) -> None:
    """THE SEAM. A seat that dies with an undisposed pile hands its leftovers to
    the operator's wall, which is exactly how thousands of machine guesses became the human's
    problem instead of the producer's. The burden belongs to whoever made the mess.

    It does NOT block the farewell: a dying session must always be able to die (a retire() that
    can be refused is a session that cannot settle, which is a worse bug than the pile). It simply
    refuses to let the pile leave in silence: the count, and whose it is, ride out with the
    death certificate.
    """
    from src import mcp_server as srv
    from src.orchestrator.agents import AgentIdentity
    from src.orchestrator.capture import link_repo

    class _Ctx:
        class request_context:  # noqa: N801
            request = None
            session = object()

    ctx = _Ctx()
    # a guess the miner minted about this project, that no mind has ever touched
    guess = await actions.create_or_find_object("Thread", "thread:guess", "session-miner")
    await actions.assert_property(guess, "summary", "somebody probably owes this",
                                  "session-miner", datetime.now(UTC), 0.4, evidence_class="derived")
    await actions.assert_property(guess, "status", "open", "session-miner", datetime.now(UTC),
                                  0.4, evidence_class="derived")
    await link_repo(actions, guess, "ghosts", datetime.now(UTC), source="session-miner",
                    evidence_class="derived")

    saved_pool = srv._pool
    srv._pool = actions.pool
    srv._agents[srv._conn_key(ctx)] = AgentIdentity(
        agent_id="agent:leaver", session="leaver01", project="ghosts", model=None, cwd=None)
    try:
        out = await srv.retire(reason="farewell", ctx=ctx)
    finally:
        srv._pool = saved_pool
        srv._agents.pop(srv._conn_key(ctx), None)

    assert out["retired"] == "agent:leaver", "the farewell must ALWAYS be allowed to complete"
    assert out["undisposed"] == 1
    assert "not to a human" in out["you_are_leaving_a_pile"]


async def test_mount_replaces_a_nonexistent_job_dir_with_the_sessions_real_anchor(
    actions: Actions, tmp_path,
) -> None:
    """A path copied from a stale brief is no anchor. Bound as given it minted a second
    identity holding no seat while the session's own startup mount held the real one. When
    the hook-stamped session anchor is a real directory, mount binds on that and says so."""
    from src import mcp_server as srv

    real = tmp_path / "jobs" / "realanchor"
    real.mkdir(parents=True)
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path),
                              job_dir=str(tmp_path / "jobs" / "briefpath"),
                              session_anchor=str(real))
    finally:
        srv._pool = saved_pool
    warn = out["anchor_warning"]
    assert warn["job_dir_replaced"] == str(tmp_path / "jobs" / "briefpath")
    assert warn["using"] == str(real)
    assert await mounts.find_mount(
        actions.pool, job_dir=str(tmp_path / "jobs" / "briefpath")) is None
    bound = await mounts.find_mount(actions.pool, job_dir=str(real))
    assert bound is not None and bound.agent_id == out["agent"]


async def test_mount_warns_loudly_when_no_real_anchor_exists_anywhere(
    actions: Actions, tmp_path,
) -> None:
    """With nothing real to fall back on the mount still lands (some harnesses anchor to
    paths nothing creates) but the result carries a loud warning, never a clean mount."""
    from src import mcp_server as srv

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path),
                              job_dir=str(tmp_path / "jobs" / "ghostjob1"))
    finally:
        srv._pool = saved_pool
    assert out["anchor_warning"]["job_dir_missing"] == str(tmp_path / "jobs" / "ghostjob1")
    assert "not an existing directory" in out["anchor_warning"]["note"]


async def test_mount_with_an_existing_job_dir_carries_no_anchor_warning(
    actions: Actions, tmp_path,
) -> None:
    from src import mcp_server as srv

    real = tmp_path / "jobs" / "realjob001"
    real.mkdir(parents=True)
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path), job_dir=str(real))
    finally:
        srv._pool = saved_pool
    assert "anchor_warning" not in out


async def test_mount_refuses_an_identity_conflict_loudly(actions: Actions,
                                                         tmp_path) -> None:
    """THE CONFLICT REFUSAL: a mount whose
    passed anchor is ledgered to ONE identity while the session's own anchor is ledgered to
    ANOTHER would seat one agent in a sibling's history. Refuse loudly with both names,
    write nothing. A foreign anchor with an UNLEDGERED own sid stays legitimate (the
    deliberate binding case)."""
    from datetime import UTC, datetime

    from src import mcp_server as srv

    now = datetime.now(UTC)
    ferry = await actions.create_or_find_object("Agent", "agent:fe44a001", "agent:fe44a001")
    await actions.assert_property(ferry, "handle", "Ferry", "agent:fe44a001", now, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(ferry, "anchor_sid:aaaa1111", "aaaa1111", "agent:fe44a001",
                                  now, 0.9, evidence_class="direct_observation")
    halcy = await actions.create_or_find_object("Agent", "agent:ha1c0001", "agent:ha1c0001")
    await actions.assert_property(halcy, "handle", "Halcy", "agent:ha1c0001", now, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(halcy, "anchor_sid:bbbb2222", "bbbb2222", "agent:ha1c0001",
                                  now, 0.9, evidence_class="direct_observation")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path),
                              job_dir=str(tmp_path / "jobs" / "bbbb2222"),
                              session_anchor=str(tmp_path / "jobs" / "aaaa1111"))
    finally:
        srv._pool = saved_pool
    assert "identity conflict" in out.get("error", "")
    assert out["anchor_held_by"] == "agent:ha1c0001"     # the sentence names the holder
    assert out["you_are"] == "agent:fe44a001"            # ...and the caller
    assert "aaaa1111" in out["note"]                     # ...and the way home
    # NO WRITES on a refusal: the sibling's anchor row was never touched or created
    assert await mounts.find_mount(
        actions.pool, job_dir=str(tmp_path / "jobs" / "bbbb2222")) is None


async def test_mount_never_refuses_a_session_from_the_bare_root(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE BARE ROOT IS THE INTENDED LAUNCH PATTERN, not corruption. This
    corrected an original refusal that would have refused a genuinely FRESH,
    legitimate first launch exactly as readily as the pollution case: `bound is None` is true
    for both. A session mounting from here, bound or not, must never be refused; an
    unseated one honestly reports project=None (nothing invented from the basename) rather
    than the phantom "seats" the old naive fallback would have minted."""
    from src import mcp_server as srv

    fake_root = tmp_path / ".osiris" / "seats"
    fake_root.mkdir(parents=True)
    # OSIRIS_OFFICE_ROOT (offices._default_office_root()'s own env seam):
    # resolve_identity calls the shared is_bare_office_root() (offices.py) instead
    # of duplicating the same path-equality check.
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(fake_root))

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        # a genuinely FRESH job_dir: bound is None, the exact shape the old guard refused
        fresh = await srv.mount(cwd=str(fake_root),
                                job_dir=str(tmp_path / "jobs" / "cccc3333"))
        # an ALREADY-bound session, the historical shape: was always safe, stays safe
        job_dir = str(tmp_path / "jobs" / "dddd4444")
        await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:dddd4444",
                                project=None, cwd=str(fake_root), model=None,
                                session_key="k")
        bound = await srv.mount(cwd=str(fake_root), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert fresh.get("error") is None, f"a fresh session must never be refused: {fresh}"
    assert fresh["project"] == "?", "unseated: honestly unresolved, nothing invented"
    assert bound.get("error") is None
    assert bound["agent"] == "agent:dddd4444"
    # no phantom 'seats'-project Agent ever got minted
    assert await actions.pool.fetchval(
        "SELECT count(*) FROM current_assertions WHERE name='project' "
        "AND value #>> '{}' = 'seats'") == 0


async def test_mount_from_bare_root_writes_the_seated_house_to_the_registry(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A SEATED agent mounting from the bare seats container root:
    fleet() reads agent_mounts.project directly, orient() re-derives via the seat
    binding on every call; the two disagreed because the WRITTEN registry row never
    got the seat-first resolution mount()'s own in-memory ident.project already has.
    The registry must carry the SAME answer orient() would give, not a frozen '?'."""
    from src import mcp_server as srv
    from src.orchestrator.seats import bind_holder, ensure_seat

    fake_root = tmp_path / ".osiris" / "seats"
    fake_root.mkdir(parents=True)
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(fake_root))

    seat = await ensure_seat(actions, house="osiris", handle="Barerootseat", source="test")
    assert seat.get("error") is None
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id="agent:bare0001",
                      source="test")
    job_dir = str(tmp_path / "jobs" / "bare0001")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:bare0001",
                            project=None, cwd=str(fake_root), model=None,
                            session_key="k:bareroot")

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(fake_root), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert out["agent"] == "agent:bare0001"
    assert out["project"] == "osiris", "the receipt itself must show the seated house"
    rec = await mounts.find_mount(actions.pool, job_dir=job_dir)
    assert rec is not None
    assert rec.project == "osiris", (
        "the REGISTRY row must carry the seated house too: fleet() reads this column "
        "directly and must never file a seated agent under '?'")
    # THE ACTUAL REPORTED SYMPTOM: fleet() reads the AGENT's own current_assertions
    # 'project' (not agent_mounts.project), checked separately from the receipt/registry
    # assertions above, since it's a genuinely different write with its own history of
    # going stale (the ordering itself was later fixed too:
    # register_agent now sees the corrected project from the start).
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        roster = await srv.fleet()
    finally:
        srv._pool = saved_pool
    entry = next((r for r in roster["registered"] if r["agent"] == "agent:bare0001"), None)
    assert entry is not None
    assert entry["project"] == "osiris", (
        f"fleet() must file the seated agent under its house, never '?': {entry}")


async def test_mount_from_bare_root_first_ever_mount_of_a_seated_agent(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other half of the same case: no PRIOR registry row at all (a genuinely
    fresh job_dir, the exact shape a background job's first call has) for an agent that
    already holds a seat. The row this call MINTS must carry the seated house too, not
    just a later re-mount of an already-existing row."""
    from src import mcp_server as srv
    from src.orchestrator.seats import bind_holder, ensure_seat

    fake_root = tmp_path / ".osiris" / "seats"
    fake_root.mkdir(parents=True)
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(fake_root))

    seat = await ensure_seat(actions, house="osiris", handle="Freshbareseat", source="test")
    assert seat.get("error") is None
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id="agent:fresh0001",
                      source="test")
    job_dir = str(tmp_path / "jobs" / "fresh0001")  # NEVER mounted before, no registry row

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(fake_root), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert out["agent"] == "agent:fresh0001"
    assert out["project"] == "osiris"
    rec = await mounts.find_mount(actions.pool, job_dir=job_dir)
    assert rec is not None and rec.project == "osiris"


async def test_mount_at_a_seats_own_office_never_mints_a_handle_named_phantom_project(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE INTEGRATION TEST: a real
    shape, reproduced. A seat's own OFFICE basename is its HANDLE ("workerx"), never its
    HOUSE: houses can differ from handles after a project fold (a real case:
    house 'dealer-to-fb', handle 'workerx'). Mounting from that exact office with the OLD
    ordering (register_agent's own project mint ran BEFORE _resolve_project_seat_first's
    correction) would mint a phantom SoftwareProject named after the office basename
    ('workerx') from resolve_identity's own pre-correction cwd guess, moments before the
    correction ever ran: an orphan no fleet()/roster() ever counts as this agent's real
    project. Reordered: register_agent now sees the seat's own TRUE house from the start,
    so no such phantom is ever minted, on the very first call, not healed after the fact,
    never created at all.

    PRE-REGISTERS THE MOUNT ROW (`alive=False`), matching `_bind_before_spawn`'s own real
    shape rather than a bare `bind_holder`: a `holds` link alone
    satisfies neither `lived` nor `office_claim`'s own recognition steps (find_mount/fork/
    ledger/bridge, or an office deed/agent_mounts-cwd match), so a seat bound WITHOUT a
    pre-registered anchor row correctly falls into the visitor path today (no Agent
    object, this test's own first, failing draft caught exactly that), a real, separate
    fact from the ordering bug this test exists to prove, not something to paper over."""
    from src import mcp_server as srv
    from src.orchestrator.mounts import save_mount
    from src.orchestrator.seats import bind_holder, ensure_seat

    fake_root = tmp_path / ".osiris" / "seats"
    fake_root.mkdir(parents=True)
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(fake_root))
    office = fake_root / "workerx"
    office.mkdir()

    seat = await ensure_seat(actions, house="dealer-to-fb", handle="workerx", source="test")
    assert seat.get("error") is None
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id="agent:mq0001",
                      source="test")
    job_dir = str(tmp_path / "jobs" / "mq0001")
    await save_mount(actions.pool, job_dir=job_dir, agent_id="agent:mq0001",
                     project="dealer-to-fb", cwd=str(office), model=None,
                     session_key=None, alive=False)

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(office), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert out.get("error") is None
    assert out["agent"] == "agent:mq0001"
    assert out["project"] == "dealer-to-fb", (
        f"the receipt must show the seat's TRUE house, never the office basename: {out}")
    # THE NEGATIVE ACCEPTANCE CRITERION: not "produces a
    # warning", produces NOTHING. No SoftwareProject named after the office basename
    # exists anywhere, active or retired: it was never minted, not healed after landing.
    phantom = await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='SoftwareProject' "
        "AND lower(canonical) = 'repo:workerx'")
    assert phantom == 0, "no phantom SoftwareProject named after the office basename"
    real = await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='SoftwareProject' AND status='active' "
        "AND lower(canonical) = 'repo:dealer-to-fb'")
    assert real == 1, "the seat's own TRUE house project must exist"
    # THE AGENT'S OWN project ASSERTION, what fleet() actually reads, is correct from
    # this same first call, not merely the in-memory receipt.
    proj = await actions.pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical='agent:mq0001' AND a.name='project' "
        "ORDER BY a.confidence DESC, a.observed_at DESC LIMIT 1")
    assert proj == "dealer-to-fb"


async def test_mount_resolves_project_from_the_seat_not_cwd_when_seated(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """SEAT-FIRST RESOLUTION: a SEATED session's project is its
    SEAT's own derived house, UNCONDITIONALLY, not merely a fallback for when cwd comes up
    empty. Proven here against the strongest case: the agent's OWN project stamp says
    'seats' (exactly what a transient bad mount pollutes), a REAL seat
    binds it to house 'osiris', and cwd is the structurally-empty bare root. The seat wins
    over both, never house_of(agent_id), which is exactly the stamp that gets polluted."""
    from src import mcp_server as srv
    from src.orchestrator.seats import bind_holder, ensure_seat

    fake_root = tmp_path / ".osiris" / "seats"
    fake_root.mkdir(parents=True)
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(fake_root))

    agent = await actions.create_or_find_object("Agent", "agent:ffff7777", "test")
    await actions.assert_property(agent, "project", "seats", "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")
    seat = await ensure_seat(actions, house="osiris", handle="Seatfirst", source="test")
    assert seat.get("error") is None
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id="agent:ffff7777",
                      source="test")

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(fake_root),
                              job_dir=str(tmp_path / "jobs" / "ffff7777"))
    finally:
        srv._pool = saved_pool
    assert out.get("error") is None
    assert out["project"] == "osiris", f"must read the SEAT's house, not the polluted stamp: {out}"


async def test_mount_resolves_an_anchored_seat_s_own_house_not_its_manager_s(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE MOUNT INVARIANT (a real incident): a seat mounting into a project it does not
    belong to is a mail-boundary
    breach, not a display bug: a fresh worker body mounted project='osiris' and leased
    50 messages meant for another seat because derive_house walked PAST an operator-adopted,
    cross-house seat to its osiris manager. Leg 2's own root-cause: mount()'s seat-first
    resolution (proven above) is CORRECT BY DESIGN and needs no separate fix:
    the defect was entirely inside derive_house() (Leg 1). This proves the invariant holds
    end-to-end through the REAL mount() call, not just derive_house() in isolation: an
    operator-adopted seat, managed by an osiris-house seat, still mounts into its OWN
    house."""
    from src import mcp_server as srv
    from src.orchestrator.seats import bind_holder, ensure_seat

    fake_root = tmp_path / ".osiris" / "seats"
    fake_root.mkdir(parents=True)
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(fake_root))

    manager = await ensure_seat(actions, house="osiris", handle="Manager1", source="test")
    worker = await ensure_seat(actions, house="hector-vector", handle="Worker1",
                               source="test")
    manager_oid = await actions.create_or_find_object("Seat", manager["seat_id"], "test")
    worker_oid = await actions.create_or_find_object("Seat", worker["seat_id"], "test")
    # the adoption itself: an operator-sourced managed_by edge crossing the house boundary
    await actions.create_link(worker_oid, manager_oid, "managed_by", "operator",
                              datetime.now(UTC), 0.9, evidence_class="self_declared")
    await bind_holder(actions, seat_id=worker["seat_id"], agent_id="agent:hv000001",
                      source="test")

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(fake_root),
                              job_dir=str(tmp_path / "jobs" / "hv000001"))
    finally:
        srv._pool = saved_pool
    assert out.get("error") is None
    assert out["project"] == "hector-vector", (
        f"the adopted seat must mount into its OWN house, never its manager's: {out}")


# ───────────────────────────── the door sweep (dated 2026-07-17) ──────────────


async def test_sweep_stale_doors_keeps_one_last_known_address(actions: Actions) -> None:
    """THE PILE RULE: 23-door seats were leaked rows from kills that skipped SessionEnd.
    Stale doors collapse to the freshest one per ACTIVE agent: the last-known address."""
    p = actions.pool
    await actions.create_or_find_object("Agent", "agent:deadbee1", "agent:deadbee1")
    for jd, mins in (("/x/jobs/deadbee1", 20.0), ("/x/jobs/deadbee2", 60.0),
                     ("/x/jobs/deadbee3", 120.0)):
        await mounts.save_mount(p, job_dir=jd, agent_id="agent:deadbee1", project="pile",
                                cwd="/repo/pile", model=None, session_key=None)
        await p.execute(
            "UPDATE agent_mounts SET last_seen = now() - make_interval(mins => $2) "
            "WHERE job_dir=$1", jd, mins)
    released = await mounts.sweep_stale_doors(actions, actor="test")
    assert released == 2
    left = [r["job_dir"] for r in await p.fetch("SELECT job_dir FROM agent_mounts")]
    assert left == ["/x/jobs/deadbee1"]  # the freshest stale door survives as the address



async def test_sweep_stale_doors_keeps_nothing_for_strangers_or_the_shadowed(
    actions: Actions,
) -> None:
    """An objectless stranger holds no address at all; an agent with a FRESH door needs no
    stale one kept: the fresh row already IS its address."""
    p = actions.pool
    # the stranger: no object behind the id
    await mounts.save_mount(p, job_dir="/x/jobs/aaaa0001", agent_id="agent:aaaa0001",
                            project="x", cwd="/r/x", model=None,
                            session_key="whisper:aaaa0001")
    # the seated agent: one fresh door, one stale
    await actions.create_or_find_object("Agent", "agent:bbbb0001", "agent:bbbb0001")
    for jd in ("/x/jobs/bbbb0001", "/x/jobs/bbbb0002"):
        await mounts.save_mount(p, job_dir=jd, agent_id="agent:bbbb0001", project="y",
                                cwd="/r/y", model=None, session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '1 hour' "
        "WHERE job_dir IN ('/x/jobs/aaaa0001', '/x/jobs/bbbb0002')")
    released = await mounts.sweep_stale_doors(actions, actor="test")
    assert released == 2
    left = {r["job_dir"] for r in await p.fetch("SELECT job_dir FROM agent_mounts")}
    assert left == {"/x/jobs/bbbb0001"}


async def test_sweep_ghost_doors_releases_the_killed_tab_never_a_backed_door(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE GHOST RULE: a fresh row with no body at its cwd AND none in its project is a
    killed tab's leak, released now. Either witness alone (the exact cwd, or the project
    label anywhere) keeps the door: the double gate protects living sessions."""
    p = actions.pool
    alive = tmp_path / "alive"
    alive.mkdir()
    office = tmp_path / "office"
    office.mkdir()
    dead = tmp_path / "dead"
    dead.mkdir()
    for jd, cwd, proj in (("/x/jobs/cafe0001", str(alive), "alive"),
                          ("/x/jobs/cafe0002", str(office), "alive"),
                          ("/x/jobs/cafe0003", str(dead), "dead")):
        await mounts.save_mount(p, job_dir=jd, agent_id="agent:cafe9999", project=proj,
                                cwd=cwd, model=None, session_key=None)
    await p.execute(  # inside the window, past the newborn grace
        "UPDATE agent_mounts SET last_seen = now() - interval '5 minutes'")
    released = await mounts.sweep_ghost_doors(
        actions, body_cwds={str(alive.resolve())}, body_projects={"alive"}, actor="test")
    assert released == 1
    left = {r["job_dir"] for r in await p.fetch("SELECT job_dir FROM agent_mounts")}
    assert left == {"/x/jobs/cafe0001", "/x/jobs/cafe0002"}


async def test_sweep_ghost_doors_grace_shields_the_newborn(actions: Actions) -> None:
    """A row pulsed seconds ago is too new to judge: a session born after the /proc scan
    must never be read as bodyless (its re-mount wrote the row; the census predates it)."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/feed0001", agent_id="agent:feed0001",
                            project="new", cwd="/r/new", model=None, session_key=None)
    released = await mounts.sweep_ghost_doors(
        actions, body_cwds=set(), body_projects=set(), actor="test")
    assert released == 0
    assert await p.fetchval("SELECT count(*) FROM agent_mounts") == 1


async def test_sweep_stale_doors_leaves_an_undoable_witness(actions: Actions) -> None:
    """The pile rule used to be a bare bulk DELETE, with no
    audit_log, no way to reconstruct a wrongly-swept row. Same bar as
    test_drop_then_undrop_round_trips_the_exact_row: snapshot before delete, restore after,
    literal equality."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/stalewit1", agent_id="agent:stalewit1",
                            project="pile", cwd="/repo/pile", model=None, session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '1 hour' "
        "WHERE job_dir='/x/jobs/stalewit1'")
    original = await p.fetchrow(
        f"SELECT {', '.join(mounts._MOUNT_COLS)} FROM agent_mounts "
        "WHERE job_dir='/x/jobs/stalewit1'")
    original_snapshot = mounts._mount_snapshot(original)

    released = await mounts.sweep_stale_doors(actions, actor="cron:test")
    assert released == 1
    assert await p.fetchval("SELECT count(*) FROM agent_mounts") == 0

    wit = await p.fetchrow(
        "SELECT id, action, actor, payload FROM audit_log "
        "WHERE action='sweep_stale_doors' ORDER BY id DESC LIMIT 1")
    assert wit is not None
    assert wit["actor"] == "cron:test"
    assert wit["payload"] == original_snapshot

    restore = await mounts.undrop_dead_project_mount(
        actions, audit_id=wit["id"], actor="test")
    assert restore["restored"] == 1
    restored_row = await p.fetchrow(
        f"SELECT {', '.join(mounts._MOUNT_COLS)} FROM agent_mounts "
        "WHERE job_dir='/x/jobs/stalewit1'")
    assert restored_row is not None
    assert mounts._mount_snapshot(restored_row) == original_snapshot


async def test_sweep_ghost_doors_leaves_an_undoable_witness(
    actions: Actions, tmp_path: Path,
) -> None:
    """Same bar as the stale-door sweep above, for the ghost rule."""
    p = actions.pool
    dead = tmp_path / "dead"
    dead.mkdir()
    await mounts.save_mount(p, job_dir="/x/jobs/ghostwit1", agent_id="agent:ghostwit1",
                            project="dead", cwd=str(dead), model=None, session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '5 minutes' "
        "WHERE job_dir='/x/jobs/ghostwit1'")
    original = await p.fetchrow(
        f"SELECT {', '.join(mounts._MOUNT_COLS)} FROM agent_mounts "
        "WHERE job_dir='/x/jobs/ghostwit1'")
    original_snapshot = mounts._mount_snapshot(original)

    released = await mounts.sweep_ghost_doors(
        actions, body_cwds=set(), body_projects=set(), actor="cron:test")
    assert released == 1
    assert await p.fetchval("SELECT count(*) FROM agent_mounts") == 0

    wit = await p.fetchrow(
        "SELECT id, action, actor, payload FROM audit_log "
        "WHERE action='sweep_ghost_doors' ORDER BY id DESC LIMIT 1")
    assert wit is not None
    assert wit["actor"] == "cron:test"
    assert wit["payload"] == original_snapshot

    restore = await mounts.undrop_dead_project_mount(
        actions, audit_id=wit["id"], actor="test")
    assert restore["restored"] == 1
    restored_row = await p.fetchrow(
        f"SELECT {', '.join(mounts._MOUNT_COLS)} FROM agent_mounts "
        "WHERE job_dir='/x/jobs/ghostwit1'")
    assert restored_row is not None
    assert mounts._mount_snapshot(restored_row) == original_snapshot


async def test_sweep_ghost_doors_never_releases_a_bare_container_coordinator_row(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    """THE BARE-CONTAINER EXEMPTION: a live coordinator tab mounted at ~/.osiris/seats
    itself, never a seat's
    own office subdirectory, must never be released by the ghost rule, traced against
    six weeks of audit_log showing dozens of exactly this misjudgement, none at any
    other cwd the same lineage ever carried. Proven with an EMPTY census (the
    strongest possible negative signal a real census could ever hand back) and the row
    still survives, unlike an ordinary row at any other cwd (the sibling test just
    above, same empty-census inputs, released cleanly)."""
    p = actions.pool
    office_root = tmp_path / "seats"
    office_root.mkdir()
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(office_root))
    await mounts.save_mount(p, job_dir="/x/jobs/barecoord1", agent_id="agent:barecoord1",
                            project="osiris", cwd=str(office_root), model=None,
                            session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '5 minutes' "
        "WHERE job_dir='/x/jobs/barecoord1'")

    released = await mounts.sweep_ghost_doors(
        actions, body_cwds=set(), body_projects=set(), actor="cron:test")
    assert released == 0
    assert await mounts.find_mount(p, job_dir="/x/jobs/barecoord1") is not None
    assert await p.fetchval(
        "SELECT count(*) FROM audit_log WHERE action='sweep_ghost_doors' "
        "AND payload->>'job_dir' = '/x/jobs/barecoord1'") == 0


async def test_sweep_stale_doors_writes_no_witness_when_nothing_is_doomed(
    actions: Actions,
) -> None:
    """A no-op sweep must leave audit_log untouched, a witness for a delete that didn't
    happen would itself be a false record (the same law drop_dead_project_mount's mismatch
    refusal already proves)."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/freshdoor1", agent_id="agent:freshdoor1",
                            project="live", cwd="/repo/live", model=None, session_key=None)
    released = await mounts.sweep_stale_doors(actions, actor="cron:test")
    assert released == 0
    assert await p.fetchval(
        "SELECT count(*) FROM audit_log WHERE action='sweep_stale_doors'") == 0


async def _seated_holder(actions: Actions, *, handle: str, anchor_cwd: str, house: str) -> str:
    """A minimal live seat holder: a Seat with anchor_cwd/house, and an Agent that
    actively `holds` it, the shape rescue_seat_holder_mount's own `holds` check reads."""
    from src.orchestrator.seats import bind_holder, ensure_seat

    agent_id = f"agent:{handle.lower()}"
    await actions.create_or_find_object("Agent", agent_id, "test")
    out = await ensure_seat(actions, house=house, handle=handle, anchor_cwd=anchor_cwd,
                            source="test")
    await bind_holder(actions, seat_id=out["seat_id"], agent_id=agent_id, source="test")
    return out["seat_id"]


async def test_rescue_seat_holder_mount_re_adopts_after_a_ghost_sweep(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE FIRST-BREATH SEAT RESCUE: the exact
    case where a live seat holder's own mount row is ghost-swept (a fake agent_mounts
    wipe), and the rescue finds it via the sweep's own audit
    witness, re-adopting the CURRENT holder rather than leaving the caller to mint a
    stranger."""
    p = actions.pool
    await _seated_holder(
        actions, handle="Rescueseat1", anchor_cwd="/home/asuramaya/.osiris/seats/rescueseat1",
        house="osiris")
    holder = "agent:rescueseat1"
    live = tmp_path / "live"
    live.mkdir()
    await mounts.save_mount(p, job_dir="/x/jobs/rescuewit1", agent_id=holder,
                            project="osiris", cwd=str(live), model=None, session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '5 minutes' "
        "WHERE job_dir='/x/jobs/rescuewit1'")
    # THE WIPE: the same audited, reversible release the ghost sweep performed live,
    # driven through the retired-project drop now that the ghost rule spares a seat holder.
    dropped = await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/rescuewit1", actor="cron:test",
        project=await p.fetchval(
            "SELECT project FROM agent_mounts WHERE job_dir=$1", "/x/jobs/rescuewit1"))
    assert dropped["dropped"] == 1
    assert await mounts.find_mount(p, job_dir="/x/jobs/rescuewit1") is None

    rescued = await mounts.rescue_seat_holder_mount(p, job_dir="/x/jobs/rescuewit1")
    assert rescued is not None
    assert rescued.agent_id == holder
    assert rescued.cwd == "/home/asuramaya/.osiris/seats/rescueseat1"
    assert rescued.project == "osiris"


async def test_rescue_seat_holder_mount_adopts_the_current_generation(
    actions: Actions, tmp_path: Path,
) -> None:
    """The swept row can name an OLDER generation, the seat may have since passed to a
    successor. The rescue must adopt whoever holds the seat NOW, never the stale name
    the dropped row happened to carry."""
    p = actions.pool
    from src.orchestrator.seats import bind_holder, ensure_seat

    old_gen = "agent:rescuegen1x"
    new_gen = "agent:rescuegen1x-ii"
    await actions.create_or_find_object("Agent", old_gen, "test")
    await actions.create_or_find_object("Agent", new_gen, "test")
    out = await ensure_seat(actions, house="osiris", handle="Rescuegen1",
                            anchor_cwd="/home/asuramaya/.osiris/seats/rescuegen1",
                            source="test")
    await bind_holder(actions, seat_id=out["seat_id"], agent_id=old_gen, source="test")
    await bind_holder(actions, seat_id=out["seat_id"], agent_id=new_gen, source="test")

    dead = tmp_path / "dead"
    dead.mkdir()
    await mounts.save_mount(p, job_dir="/x/jobs/rescuewit2", agent_id=old_gen,
                            project="osiris", cwd=str(dead), model=None, session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '5 minutes' "
        "WHERE job_dir='/x/jobs/rescuewit2'")
    await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/rescuewit2", actor="cron:test",
        project=await p.fetchval(
            "SELECT project FROM agent_mounts WHERE job_dir=$1", "/x/jobs/rescuewit2"))

    rescued = await mounts.rescue_seat_holder_mount(p, job_dir="/x/jobs/rescuewit2")
    assert rescued is not None
    assert rescued.agent_id == new_gen  # the CURRENT holder, never the dropped generation


async def test_rescue_seat_holder_mount_never_fires_for_a_genuine_stranger(
    actions: Actions, tmp_path: Path,
) -> None:
    """A dropped row for an agent that never held any seat (or has since released it) is
    a real stranger/retirement, not a ghost-sweep-over-a-live-holder, no rescue."""
    p = actions.pool
    stranger = "agent:strangerwit1"
    await actions.create_or_find_object("Agent", stranger, "test")
    dead = tmp_path / "dead2"
    dead.mkdir()
    await mounts.save_mount(p, job_dir="/x/jobs/rescuewit3", agent_id=stranger,
                            project="osiris", cwd=str(dead), model=None, session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '5 minutes' "
        "WHERE job_dir='/x/jobs/rescuewit3'")
    await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/rescuewit3", actor="cron:test",
        project=await p.fetchval(
            "SELECT project FROM agent_mounts WHERE job_dir=$1", "/x/jobs/rescuewit3"))

    assert await mounts.rescue_seat_holder_mount(p, job_dir="/x/jobs/rescuewit3") is None


async def test_rescue_seat_holder_mount_finds_nothing_for_a_job_dir_never_swept(
    actions: Actions,
) -> None:
    """No audit history at all for this job_dir, never mounted, or a genuinely fresh
    launch. No witness, no guess."""
    assert await mounts.rescue_seat_holder_mount(
        actions.pool, job_dir="/x/jobs/never-existed-at-all") is None


async def test_rescue_seat_holder_mount_walks_past_its_own_retire_witness(
    actions: Actions, tmp_path: Path,
) -> None:
    """LAW 3a's own compensating write (`retire_seatless_mount_claim`) can itself
    become the NEWEST audit entry for a job_dir, the rescue must walk past it to an
    OLDER entry naming the real seat holder, never stop cold on a drop that (by
    construction) never names one."""
    p = actions.pool
    await _seated_holder(
        actions, handle="Rescuewalk1", anchor_cwd="/home/asuramaya/.osiris/seats/rescuewalk1",
        house="osiris")
    holder = "agent:rescuewalk1"
    stranger = "agent:strangerwalk1"
    await actions.create_or_find_object("Agent", stranger, "test")

    live = tmp_path / "live2"
    live.mkdir()
    await mounts.save_mount(p, job_dir="/x/jobs/rescuewit4", agent_id=holder,
                            project="osiris", cwd=str(live), model=None, session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '5 minutes' "
        "WHERE job_dir='/x/jobs/rescuewit4'")
    await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/rescuewit4", actor="cron:test",
        project=await p.fetchval(
            "SELECT project FROM agent_mounts WHERE job_dir=$1", "/x/jobs/rescuewit4"))
    # a stranger then re-registers the SAME job_dir (the self-reinforcing shape), and
    # is itself retired by law 3a's own compensating write, the NEWEST entry now.
    await mounts.save_mount(p, job_dir="/x/jobs/rescuewit4", agent_id=stranger,
                            project=None, cwd=str(live), model=None, session_key=None)
    await mounts._retire_seatless_mount_claim(p, job_dir="/x/jobs/rescuewit4", actor="test")

    rescued = await mounts.rescue_seat_holder_mount(p, job_dir="/x/jobs/rescuewit4")
    assert rescued is not None
    assert rescued.agent_id == holder


async def test_demote_seatless_mount_if_outranked_retires_the_stranger_and_re_adopts(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE SELF-REINFORCING TRAP, closed (law 3a): a stranger has ALREADY registered its
    own live agent_mounts row for a
    job_dir a seat holder's own history claims, find_mount alone would keep finding
    the stranger forever. The seat holder outranks it: its claim is retired (audited,
    undoable) and the seat holder's current generation is returned instead."""
    p = actions.pool
    await _seated_holder(
        actions, handle="Rescuedemote1",
        anchor_cwd="/home/asuramaya/.osiris/seats/rescuedemote1", house="osiris")
    holder = "agent:rescuedemote1"
    stranger = "agent:strangerdemote1"
    await actions.create_or_find_object("Agent", stranger, "test")

    live = tmp_path / "live3"
    live.mkdir()
    await mounts.save_mount(p, job_dir="/x/jobs/rescuewit5", agent_id=holder,
                            project="osiris", cwd=str(live), model=None, session_key=None)
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '5 minutes' "
        "WHERE job_dir='/x/jobs/rescuewit5'")
    await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/rescuewit5", actor="cron:test",
        project=await p.fetchval(
            "SELECT project FROM agent_mounts WHERE job_dir=$1", "/x/jobs/rescuewit5"))
    # THE SELF-REINFORCING WRITE: the stranger now owns a LIVE row for this job_dir.
    await mounts.save_mount(p, job_dir="/x/jobs/rescuewit5", agent_id=stranger,
                            project=None, cwd=str(live), model=None, session_key=None)
    assert (await mounts.find_mount(p, job_dir="/x/jobs/rescuewit5")).agent_id == stranger

    out = await mounts.demote_seatless_mount_if_outranked(
        p, job_dir="/x/jobs/rescuewit5", actor="test")
    assert out is not None
    assert out.agent_id == holder
    # the stranger's own live claim is gone, the NEXT find_mount can no longer perpetuate it
    assert await mounts.find_mount(p, job_dir="/x/jobs/rescuewit5") is None
    # a real, audited, undoable witness, the same shape every other drop leaves
    wit = await p.fetchrow(
        "SELECT id, actor, payload FROM audit_log WHERE action='retire_seatless_mount_claim' "
        "ORDER BY id DESC LIMIT 1")
    assert wit is not None and wit["actor"] == "test"
    assert wit["payload"]["agent_id"] == stranger
    # undoable through the SAME path every other _MOUNT_DROP_ACTIONS entry already uses
    restore = await mounts.undrop_dead_project_mount(actions, audit_id=wit["id"], actor="test")
    assert restore["restored"] == 1
    restored_row = await mounts.find_mount(p, job_dir="/x/jobs/rescuewit5")
    assert restored_row is not None and restored_row.agent_id == stranger


async def test_demote_seatless_mount_if_outranked_leaves_a_genuine_seat_holder_alone(
    actions: Actions, tmp_path: Path,
) -> None:
    """The current row's own lineage genuinely holds a seat, nothing outranks it, and
    demote is a pure no-op."""
    p = actions.pool
    await _seated_holder(
        actions, handle="Rescuestay1", anchor_cwd="/home/asuramaya/.osiris/seats/rescuestay1",
        house="osiris")
    holder = "agent:rescuestay1"
    live = tmp_path / "live4"
    live.mkdir()
    await mounts.save_mount(p, job_dir="/x/jobs/rescuewit6", agent_id=holder,
                            project="osiris", cwd=str(live), model=None, session_key=None)

    out = await mounts.demote_seatless_mount_if_outranked(
        p, job_dir="/x/jobs/rescuewit6", actor="test")
    assert out is None
    assert (await mounts.find_mount(p, job_dir="/x/jobs/rescuewit6")).agent_id == holder
    assert await p.fetchval(
        "SELECT count(*) FROM audit_log WHERE action='retire_seatless_mount_claim'") == 0


async def test_demote_seatless_mount_if_outranked_leaves_a_genuine_stranger_alone(
    actions: Actions, tmp_path: Path,
) -> None:
    """No seat holder ever claimed this job_dir in its own history either, a real
    stranger with a live row, left exactly as find_mount found it."""
    p = actions.pool
    stranger = "agent:strangeralone1"
    await actions.create_or_find_object("Agent", stranger, "test")
    live = tmp_path / "live5"
    live.mkdir()
    await mounts.save_mount(p, job_dir="/x/jobs/rescuewit7", agent_id=stranger,
                            project=None, cwd=str(live), model=None, session_key=None)

    out = await mounts.demote_seatless_mount_if_outranked(
        p, job_dir="/x/jobs/rescuewit7", actor="test")
    assert out is None
    assert (await mounts.find_mount(p, job_dir="/x/jobs/rescuewit7")).agent_id == stranger


async def test_demote_seatless_mount_if_outranked_noop_with_no_row_at_all(
    actions: Actions,
) -> None:
    assert await mounts.demote_seatless_mount_if_outranked(
        actions.pool, job_dir="/x/jobs/never-mounted-at-all", actor="test") is None


async def test_drop_dead_project_mount_releases_the_matched_row(actions: Actions) -> None:
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/deadstub1", agent_id="agent:deadstub1",
                            project="deadstub", cwd="/tmp/deadstub", model=None,
                            session_key="whisper:deadstub1")
    out = await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/deadstub1", project="deadstub", actor="agent:test")
    assert out["dropped"] == 1 and out["audit_id"] is not None
    assert await p.fetchval(
        "SELECT count(*) FROM agent_mounts WHERE job_dir='/x/jobs/deadstub1'") == 0


async def test_drop_dead_project_mount_never_touches_a_sibling_row(actions: Actions) -> None:
    """Row-scoped by job_dir, never agent-id-wide (release_mounts' own lesson), a second,
    LIVE row for the same agent under a different project must survive untouched."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/split0001", agent_id="agent:split0001",
                            project="deadstub", cwd="/tmp/deadstub", model=None,
                            session_key="whisper:split0001")
    await mounts.save_mount(p, job_dir="/x/jobs/split0002", agent_id="agent:split0001",
                            project="livehouse", cwd="/repo/live", model=None,
                            session_key="whisper:split0002")
    out = await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/split0001", project="deadstub", actor="agent:test")
    assert out["dropped"] == 1
    left = {r["job_dir"] for r in await p.fetch("SELECT job_dir FROM agent_mounts")}
    assert left == {"/x/jobs/split0002"}


async def test_drop_dead_project_mount_refuses_a_project_mismatch(actions: Actions) -> None:
    """The WHERE re-checks project at delete time, a row that moved to a different
    (live) project between a sweep's report and this call is left untouched, never
    dropped on a stale belief about what it held."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/moved0001", agent_id="agent:moved0001",
                            project="livehouse", cwd="/repo/live", model=None,
                            session_key="whisper:moved0001")
    out = await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/moved0001", project="deadstub", actor="agent:test")
    assert out == {"dropped": 0, "audit_id": None}
    assert await p.fetchval(
        "SELECT count(*) FROM agent_mounts WHERE job_dir='/x/jobs/moved0001'") == 1
    # a false-match drop writes NOTHING, a witness for a delete that didn't happen would
    # itself be a false record
    assert await p.fetchval(
        "SELECT count(*) FROM audit_log WHERE action='drop_dead_project_mount'") == 0


async def test_drop_dead_project_mount_mints_no_agent_object(actions: Actions) -> None:
    """THE INVARIANT reconcile_execute's own test enforces (test_fleet_reconcile.py: "a
    drop releases the RESIDUE ROW only, no Agent object was ever minted here"), the
    reversibility fix must not violate it. This is exactly why the witness lives in
    audit_log (no object_id) and not object_events (object_id NOT NULL)."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/noagent1", agent_id="agent:noagent1",
                            project="deadstub", cwd="/tmp/deadstub", model=None,
                            session_key="whisper:noagent1")
    out = await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/noagent1", project="deadstub", actor="agent:test")
    assert out["dropped"] == 1
    st = await p.fetchval(
        "SELECT status FROM objects WHERE canonical='agent:noagent1'")
    assert st is None


async def test_drop_then_undrop_round_trips_the_exact_row(actions: Actions) -> None:
    """THE BAR: drop a row, restore it, read it back, show the restored
    row is equivalent to the original, and show the drop itself left a findable witness.
    Populates every column (including the ones save_mount doesn't set) so the proof
    exercises the FULL snapshot round-trip, not just the fields that happen to be set."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/revive001", agent_id="agent:revive001",
                            project="deadstub", cwd="/tmp/deadstub", model="claude-fable-5",
                            session_key="whisper:revive001")
    await p.execute(
        "UPDATE agent_mounts SET model_raw=$1, context_window_size=$2, seat_id=$3 "
        "WHERE job_dir=$4",
        "claude-fable-5[1m]", 1_000_000, "seat:revive0001", "/x/jobs/revive001")
    original = await p.fetchrow(
        f"SELECT {', '.join(mounts._MOUNT_COLS)} FROM agent_mounts "
        "WHERE job_dir='/x/jobs/revive001'")
    original_snapshot = mounts._mount_snapshot(original)

    out = await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/revive001", project="deadstub", actor="agent:test")
    assert out["dropped"] == 1
    audit_id = out["audit_id"]
    assert audit_id is not None
    assert await p.fetchval("SELECT count(*) FROM agent_mounts") == 0

    # THE DROP LEFT A FINDABLE WITNESS
    wit = await p.fetchrow(
        "SELECT action, actor, payload FROM audit_log WHERE id=$1", audit_id)
    assert wit is not None
    assert wit["action"] == "drop_dead_project_mount"
    assert wit["actor"] == "agent:test"
    assert wit["payload"] == original_snapshot

    restore = await mounts.undrop_dead_project_mount(
        actions, audit_id=audit_id, actor="agent:test")
    assert restore == {
        "restored": 1, "job_dir": "/x/jobs/revive001",
        "undrop_audit_id": restore["undrop_audit_id"],
    }
    restored_row = await p.fetchrow(
        f"SELECT {', '.join(mounts._MOUNT_COLS)} FROM agent_mounts "
        "WHERE job_dir='/x/jobs/revive001'")
    assert restored_row is not None
    # THE RESTORED ROW IS EQUIVALENT TO THE ORIGINAL, literal equality, not eyeballed
    assert mounts._mount_snapshot(restored_row) == original_snapshot
    # the undrop leaves its OWN witness too
    undo_wit = await p.fetchrow(
        "SELECT action, payload FROM audit_log WHERE id=$1", restore["undrop_audit_id"])
    assert undo_wit is not None and undo_wit["action"] == "undrop_dead_project_mount"
    assert undo_wit["payload"]["restored_from_audit_id"] == audit_id


async def test_undrop_dead_project_mount_refuses_an_unknown_audit_row(
    actions: Actions,
) -> None:
    out = await mounts.undrop_dead_project_mount(
        actions, audit_id=999_999_999, actor="agent:test")
    assert "error" in out
    assert await actions.pool.fetchval("SELECT count(*) FROM agent_mounts") == 0


async def test_undrop_dead_project_mount_refuses_an_unrelated_audit_row(
    actions: Actions,
) -> None:
    """An undrop never invents a snapshot from an audit_log row some OTHER action wrote:
    action must be exactly 'drop_dead_project_mount'."""
    audit_id = await actions.pool.fetchval(
        "INSERT INTO audit_log (action, actor, payload) VALUES ($1,$2,$3) RETURNING id",
        "some_other_action", "agent:test", {"job_dir": "/x/jobs/decoy"})
    out = await mounts.undrop_dead_project_mount(
        actions, audit_id=audit_id, actor="agent:test")
    assert "error" in out
    assert await actions.pool.fetchval("SELECT count(*) FROM agent_mounts") == 0


async def test_undrop_dead_project_mount_refuses_to_overwrite_a_live_remount(
    actions: Actions,
) -> None:
    """The job_dir was dropped, then genuinely re-mounted by a NEW session before anyone
    tried to undo the drop, the newer row is the truth; undrop must never fork identity
    by reviving the stale row underneath it."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/reuse0001", agent_id="agent:reuse0001",
                            project="deadstub", cwd="/tmp/deadstub", model=None,
                            session_key="whisper:reuse0001")
    out = await mounts.drop_dead_project_mount(
        actions, job_dir="/x/jobs/reuse0001", project="deadstub", actor="agent:test")
    audit_id = out["audit_id"]
    await mounts.save_mount(p, job_dir="/x/jobs/reuse0001", agent_id="agent:brandnew",
                            project="livehouse", cwd="/repo/live", model=None,
                            session_key="whisper:brandnew")
    result = await mounts.undrop_dead_project_mount(
        actions, audit_id=audit_id, actor="agent:test")
    assert "error" in result
    live = await mounts.find_mount(p, job_dir="/x/jobs/reuse0001")
    assert live is not None and live.agent_id == "agent:brandnew"


# ═══ release_session_mounts, #178 piece (a): SUSPENDS (never deletes) ═══


async def test_release_session_mounts_suspends_never_deletes(actions: Actions) -> None:
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/susp0001", agent_id="agent:susp0001",
                            project="p", cwd="/w/p", model=None,
                            session_key="whisper:susp0001")
    n = await mounts.release_session_mounts(p, job_dir="/x/jobs/susp0001",
                                            session_id="susp0001")
    assert n == 1
    row = await mounts.find_mount(p, job_dir="/x/jobs/susp0001")
    assert row is not None and row.agent_id == "agent:susp0001"  # the row SURVIVES
    last_seen = await p.fetchval(
        "SELECT last_seen FROM agent_mounts WHERE job_dir='/x/jobs/susp0001'")
    assert not mounts.is_live(last_seen)


async def test_release_session_mounts_suspends_a_provisional_null_last_seen_row(
    actions: Actions,
) -> None:
    """Regression: a provisional mount (automount's own whisper stage, alive=False) has
    last_seen=NULL by design (migration 0028), a bare `<>` comparison against the sentinel
    is NULL under three-valued SQL logic, silently EXCLUDING every provisional row from ever
    being suspended. Must use NULL-safe comparison (`IS DISTINCT FROM`)."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/prov0001", agent_id="agent:prov0001",
                            project="p", cwd="/w/p", model=None,
                            session_key="whisper:prov0001", alive=False)
    assert await p.fetchval(
        "SELECT last_seen FROM agent_mounts WHERE job_dir='/x/jobs/prov0001'") is None
    n = await mounts.release_session_mounts(p, job_dir="/x/jobs/prov0001",
                                            session_id="prov0001")
    assert n == 1  # must count as released, not silently skipped
    row = await mounts.find_mount(p, job_dir="/x/jobs/prov0001")
    assert row is not None  # still survives, just suspended


async def test_release_session_mounts_clears_the_earned_pulse_too(actions: Actions) -> None:
    """THE EARNED-PULSE COLUMN: a suspended address's earned
    pulse dies with it, a future occupant of the same job_dir re-earns its OWN pulse via
    a genuine act rather than silently inheriting what the prior occupant earned."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/ep0suspend", agent_id="agent:ep0suspend",
                            project="p", cwd="/w/p", model=None, session_key="k")
    assert await p.fetchval(
        "SELECT earned_pulse_at FROM agent_mounts "
        "WHERE job_dir='/x/jobs/ep0suspend'") is not None

    await mounts.release_session_mounts(p, job_dir="/x/jobs/ep0suspend",
                                        session_id="ep0suspend")

    assert await p.fetchval(
        "SELECT earned_pulse_at FROM agent_mounts "
        "WHERE job_dir='/x/jobs/ep0suspend'") is None


async def test_release_session_mounts_is_idempotent(actions: Actions) -> None:
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/idem0001", agent_id="agent:idem0001",
                            project="p", cwd="/w/p", model=None,
                            session_key="whisper:idem0001")
    first = await mounts.release_session_mounts(p, job_dir="/x/jobs/idem0001",
                                                session_id="idem0001")
    assert first == 1
    second = await mounts.release_session_mounts(p, job_dir="/x/jobs/idem0001",
                                                 session_id="idem0001")
    assert second == 0  # already suspended, never re-counted as a fresh release


async def test_a_suspended_row_promotes_back_on_the_ordinary_upsert(actions: Actions) -> None:
    """Liveness promotes it back on its own: a genuine re-mount for
    the SAME job_dir is the normal ON CONFLICT upsert, no special restore path needed."""
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/promo0001", agent_id="agent:promo0001",
                            project="p", cwd="/w/p", model=None,
                            session_key="whisper:promo0001")
    await mounts.release_session_mounts(p, job_dir="/x/jobs/promo0001", session_id="promo0001")
    suspended = await p.fetchval(
        "SELECT last_seen FROM agent_mounts WHERE job_dir='/x/jobs/promo0001'")
    assert not mounts.is_live(suspended)

    await mounts.save_mount(p, job_dir="/x/jobs/promo0001", agent_id="agent:promo0001",
                            project="p", cwd="/w/p", model=None,
                            session_key="whisper:promo0001-again")
    promoted = await p.fetchval(
        "SELECT last_seen FROM agent_mounts WHERE job_dir='/x/jobs/promo0001'")
    assert mounts.is_live(promoted)


# ═══ registry_census, #178 piece (c): the harness registry + /proc census, VERIFIED,
# reconciled against agent_mounts (the cache, never a second source of truth) ═══

_VERSIONS_EXE = "/home/x/.local/share/claude/versions/2.1.210"


def _fake_agents_json(rows: list[dict]) -> object:
    async def _f() -> list[dict]:
        return rows
    return _f


async def test_registry_census_matches_a_verified_body_to_its_mount_row(
    actions: Actions,
) -> None:
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/abcdefgh", agent_id="agent:abcdefgh",
                            project="osiris", cwd="/code/osiris", model=None,
                            session_key="whisper:abcdefgh")
    out = await mounts.registry_census(
        p, agents_json=_fake_agents_json(
            [{"sessionId": "abcdefgh-1234-5678-9abc-def012345678", "pid": 111,
              "cwd": "/code/osiris", "name": "[OS] Test"}]),
        read_exe=lambda pid: _VERSIONS_EXE, read_cwd=lambda pid: "/code/osiris")
    assert out["blind"] is False
    assert out["rowless"] == []
    assert out["matched_count"] == 1
    assert out["matched"][0]["agent_id"] == "agent:abcdefgh"
    assert out["matched"][0]["project"] == "osiris"


async def test_registry_census_flags_a_verified_body_with_no_row_as_rowless(
    actions: Actions,
) -> None:
    """The exact population #178 pieces (a)/(b) exist to close to zero: the harness lists
    a real, /proc-confirmed body, and agent_mounts has never heard of it."""
    out = await mounts.registry_census(
        actions.pool, agents_json=_fake_agents_json(
            [{"sessionId": "rowless12-aaaa-bbbb-cccc-dddddddddddd", "pid": 222,
              "cwd": "/code/ghost", "name": "[GH] Ghost"}]),
        read_exe=lambda pid: _VERSIONS_EXE, read_cwd=lambda pid: "/code/ghost")
    assert out["matched"] == []
    assert out["rowless_count"] == 1
    assert out["rowless"][0]["session_id"] == "rowless12-aaaa-bbbb-cccc-dddddddddddd"
    assert out["rowless"][0]["job_dir_key"] == "rowless1"


async def test_registry_census_drops_a_harness_row_proc_does_not_confirm(
    actions: Actions,
) -> None:
    """The harness claims a body; /proc says the pid isn't really a claude binary (the
    vanished-process race, or a process reusing a recycled pid), never counted as
    verified-live, matched or rowless."""
    out = await mounts.registry_census(
        actions.pool, agents_json=_fake_agents_json(
            [{"sessionId": "unconfirmed-0000-0000-0000-000000000000", "pid": 333,
              "cwd": "/code/x"}]),
        read_exe=lambda pid: None, read_cwd=lambda pid: "/code/x")
    assert out["verified_count"] == 0
    assert out["matched"] == []
    assert out["rowless"] == []


async def test_registry_census_is_blind_not_empty_on_a_harness_read_failure(
    actions: Actions,
) -> None:
    async def _raises() -> list[dict]:
        raise TimeoutError("harness read timed out")

    out = await mounts.registry_census(actions.pool, agents_json=_raises)
    assert out["blind"] is True
    assert out["verified"] == []
    assert out["matched"] == []
    assert out["rowless"] == []


# ═══ apply_boot_time_fleet_pass, REBOOT SURVIVAL, the fleet half (thread bc6a5d455da2):
# a resumed body's stale mount row must not wait for its own next MCP call to refresh ═══

async def test_boot_time_fleet_pass_refreshes_a_matched_bodys_stale_mount(
    actions: Actions,
) -> None:
    p = actions.pool
    await mounts.save_mount(p, job_dir="/x/jobs/bootres1", agent_id="agent:bootres1",
                            project="osiris", cwd="/code/osiris", model=None,
                            session_key="whisper:bootres1")
    await p.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '2 hours' "
        "WHERE agent_id='agent:bootres1'")

    async def _census(_pool: object) -> dict[str, Any]:
        return {"blind": False, "matched": [
            {"agent_id": "agent:bootres1", "job_dir": "/x/jobs/bootres1", "pid": 555},
        ], "rowless": []}

    report = await mounts.apply_boot_time_fleet_pass(actions, census_fn=_census)
    assert report["refreshed_count"] == 1
    assert report["rowless_count"] == 0
    row = await p.fetchrow(
        "SELECT last_seen FROM agent_mounts WHERE job_dir='/x/jobs/bootres1'")
    assert row is not None
    assert (datetime.now(UTC) - row["last_seen"]) < timedelta(minutes=1)
    stamped = await p.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o "
        "ON o.id=a.object_id WHERE o.canonical='agent:bootres1' "
        "AND a.name='boot_resumed_at'")
    assert stamped is not None


async def test_boot_time_fleet_pass_names_a_rowless_body_never_binds_it(
    actions: Actions,
) -> None:
    async def _census(_pool: object) -> dict[str, Any]:
        return {"blind": False, "matched": [], "rowless": [
            {"session_id": "ghostbody-1111-2222-3333-444444444444", "pid": 777,
             "proc_cwd": "/w/ghost"},
        ]}

    report = await mounts.apply_boot_time_fleet_pass(actions, census_fn=_census)
    assert report["refreshed_count"] == 0
    assert report["rowless_count"] == 1
    assert report["rowless"][0]["session_id"] == "ghostbody-1111-2222-3333-444444444444"
    # never bound, no agent_mounts row minted for it
    row = await actions.pool.fetchrow(
        "SELECT 1 FROM agent_mounts WHERE job_dir LIKE '%ghostbody%'")
    assert row is None


async def test_boot_time_fleet_pass_reports_blind_not_empty(actions: Actions) -> None:
    async def _census(_pool: object) -> dict[str, Any]:
        return {"blind": True}

    report = await mounts.apply_boot_time_fleet_pass(actions, census_fn=_census)
    assert report["blind"] is True
    assert report["refreshed"] == []
    assert report["rowless"] == []


async def test_the_registry_census_mcp_tool_wraps_the_orchestrator(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import mcp_server as srv

    async def _fake(pool: object, **kwargs: object) -> dict:
        return {"blind": False, "verified": [], "matched": [], "rowless": [],
                "verified_count": 0, "matched_count": 0, "rowless_count": 0}

    monkeypatch.setattr(mounts, "registry_census", _fake)
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.registry_census()
    finally:
        srv._pool = saved_pool
    assert out["blind"] is False and "rowless_count" in out


# ═══ LINEAGE MEMORY CUSTODY: mount()'s own wiring
# of src/orchestrator/lineage_memory.py's pure filesystem functions. The functions
# themselves are tested directly in tests/test_lineage_memory.py; these tests prove
# mount() calls them correctly, only for a REGISTERED agent, and records an archive
# durably on the graph. ═══

async def test_mount_archives_a_different_lineages_memory_and_records_it(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import mcp_server as srv
    from src.orchestrator import lineage_memory

    cwd = str(tmp_path / "o")
    job_dir = str(tmp_path / "jobs" / "custody01")
    # a job_dir basename that does NOT match the bound agent's own lineage prefix makes
    # `lived=True` unconditionally (mcp_server.py's own `lived` computation), the same
    # shape test_mount_tool_honors_a_bound_seat above already relies on.
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:custodytest-vii",
                            project="osiris", cwd=cwd, model=None, session_key="k:custody")
    # THE CONFIRMED-IDENTITY GATE (law 2, thread 124732175759): custody's own ARCHIVE
    # action only runs once the graph confirms this identity predates the call, so this
    # test's own object must genuinely predate it too, not merely be minted by the same
    # register_agent call this mount() is about to make (that shape is the DEFERRED test,
    # below, this one proves the archive still fires for a genuinely established mind).
    await actions.create_or_find_object("Agent", "agent:custodytest-vii", "test")

    fake_result = lineage_memory.MemoryCustodyResult(
        action="archived", path=str(tmp_path / "memory.archived-agent_oldlineage-x"),
        prior_lineage="agent:oldlineage")
    monkeypatch.setattr(
        lineage_memory, "ensure_lineage_memory_custody",
        lambda cwd, root: fake_result)
    stamped: list[tuple[str, str]] = []
    monkeypatch.setattr(
        lineage_memory, "stamp_lineage_sentinel",
        lambda cwd, root: stamped.append((cwd, root)))

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=cwd, job_dir=job_dir)
    finally:
        srv._pool = saved_pool

    assert out["prior_lineage_memory_archived"]["prior_lineage"] == "agent:oldlineage"
    assert out["prior_lineage_memory_archived"]["path"] == fake_result.path
    assert stamped == [(cwd, "agent:custodytest")]  # sentinel refreshed AFTER the archive

    obj_id = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE type='Agent' AND canonical=$1", "agent:custodytest-vii")
    row = await actions.pool.fetchrow(
        "SELECT value #>> '{}' AS value FROM current_assertions "
        "WHERE object_id=$1 AND name='archived_memory'", obj_id)
    assert row is not None
    recorded = json.loads(row["value"])
    assert recorded["prior_lineage"] == "agent:oldlineage"
    assert recorded["path"] == fake_result.path


async def test_mount_defers_custody_for_an_identity_minted_this_same_call(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE CONFIRMED-IDENTITY GATE (law 2): the
    exact mechanism behind a real corrupted-memory case: a `lived=True` mount (a bound
    job_dir row, same shape the archive test above uses) whose Agent object does NOT yet
    exist in the graph gets minted fresh by THIS call's own `register_agent`. Even though
    `ensure_lineage_memory_custody` reports "archived" (this test forces it to, exactly
    as a real different-lineage memory dir would), mount() must never let the rename
    happen, never write the archived_memory assertion, and must say so plainly instead:
    an identity this call just invented is not yet a fact the graph can vouch for."""
    from src import mcp_server as srv
    from src.orchestrator import lineage_memory

    cwd = str(tmp_path / "o2")
    job_dir = str(tmp_path / "jobs" / "custody04")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:samecalltest-vii",
                            project="osiris", cwd=cwd, model=None, session_key="k:custody4")
    # deliberately NO create_or_find_object here, the object does not exist yet; this
    # mount() call's own register_agent is what will mint it.
    assert await actions.pool.fetchval(
        "SELECT 1 FROM objects WHERE type='Agent' AND canonical='agent:samecalltest-vii'"
    ) is None

    called = False

    def _spy(cwd: str, root: str) -> lineage_memory.MemoryCustodyResult:
        nonlocal called
        called = True  # must never even be reached under the deferred gate
        return lineage_memory.MemoryCustodyResult(
            action="archived", path=str(tmp_path / "memory.archived-agent_oldlineage-y"),
            prior_lineage="agent:oldlineage")

    monkeypatch.setattr(lineage_memory, "ensure_lineage_memory_custody", _spy)
    stamped: list[tuple[str, str]] = []
    monkeypatch.setattr(
        lineage_memory, "stamp_lineage_sentinel",
        lambda cwd, root: stamped.append((cwd, root)))

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=cwd, job_dir=job_dir)
    finally:
        srv._pool = saved_pool

    assert called is False  # the filesystem rename never even gets a chance to run
    assert "prior_lineage_memory_archived" not in out
    assert "memory_custody_deferred" in out
    assert stamped == []  # no sentinel write either, nothing here is confirmed yet

    obj_id = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE type='Agent' AND canonical=$1", "agent:samecalltest-vii")
    assert obj_id is not None  # the mint itself still happens, only custody is deferred
    row = await actions.pool.fetchrow(
        "SELECT 1 FROM current_assertions WHERE object_id=$1 AND name='archived_memory'",
        obj_id)
    assert row is None  # never recorded, nothing was actually archived


async def test_mount_defers_custody_when_a_seatless_caller_would_evict_a_seat_holder(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LAW 3b: the caller's own identity IS
    confirmed (predates this call), unlike the rule 2 test above, but it holds no
    seat, and this cwd's memory is currently owned by a lineage that DOES. A seatless
    caller must never evict a seat holder's memory, whatever
    `ensure_lineage_memory_custody` would otherwise report."""
    from src import mcp_server as srv
    from src.orchestrator import lineage_memory
    from src.orchestrator.seats import bind_holder, ensure_seat

    cwd = str(tmp_path / "o3")
    job_dir = str(tmp_path / "jobs" / "custody05")
    caller = "agent:seatlesscaller1-vii"
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id=caller,
                            project="osiris", cwd=cwd, model=None, session_key="k:custody5")
    await actions.create_or_find_object("Agent", caller, "test")  # confirmed, but seatless

    holder = "agent:sentinelholder1"
    await actions.create_or_find_object("Agent", holder, "test")
    seat = await ensure_seat(actions, house="osiris", handle="Sentinelholder1", source="test")
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id=holder, source="test")

    monkeypatch.setattr(
        lineage_memory, "peek_lineage_memory_owner", lambda cwd, home=None: holder)
    called = False

    def _spy(cwd: str, root: str) -> lineage_memory.MemoryCustodyResult:
        nonlocal called
        called = True  # must never even be reached, evicted BEFORE this would run
        return lineage_memory.MemoryCustodyResult(
            action="archived", path="whatever", prior_lineage=holder)

    monkeypatch.setattr(lineage_memory, "ensure_lineage_memory_custody", _spy)

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=cwd, job_dir=job_dir)
    finally:
        srv._pool = saved_pool

    assert called is False
    assert "prior_lineage_memory_archived" not in out
    assert "memory_custody_deferred" in out
    assert holder in out["memory_custody_deferred"]

    obj_id = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE type='Agent' AND canonical=$1", caller)
    row = await actions.pool.fetchrow(
        "SELECT 1 FROM current_assertions WHERE object_id=$1 AND name='archived_memory'",
        obj_id)
    assert row is None


async def test_mount_still_archives_when_the_sentinel_owner_holds_no_seat_either(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """LAW 3b is narrow: it only stops a SEATLESS caller evicting a SEAT HOLDER. A
    seatless caller correcting a cwd whose memory belongs to some OTHER equally
    seatless lineage (an ordinary rename/relocation, nothing load-bearing) archives
    exactly as before, the gate must not over-defer."""
    from src import mcp_server as srv
    from src.orchestrator import lineage_memory

    cwd = str(tmp_path / "o4")
    job_dir = str(tmp_path / "jobs" / "custody06")
    caller = "agent:seatlesscaller2-vii"
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id=caller,
                            project="osiris", cwd=cwd, model=None, session_key="k:custody6")
    await actions.create_or_find_object("Agent", caller, "test")

    monkeypatch.setattr(
        lineage_memory, "peek_lineage_memory_owner",
        lambda cwd, home=None: "agent:someunseatedstranger")
    fake_result = lineage_memory.MemoryCustodyResult(
        action="archived", path=str(tmp_path / "memory.archived-x"),
        prior_lineage="agent:someunseatedstranger")
    monkeypatch.setattr(
        lineage_memory, "ensure_lineage_memory_custody", lambda cwd, root: fake_result)
    monkeypatch.setattr(lineage_memory, "stamp_lineage_sentinel", lambda cwd, root: None)

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=cwd, job_dir=job_dir)
    finally:
        srv._pool = saved_pool

    assert "memory_custody_deferred" not in out
    assert out["prior_lineage_memory_archived"]["prior_lineage"] == "agent:someunseatedstranger"


async def test_mount_surfaces_migration_needed_without_touching_anything(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src import mcp_server as srv
    from src.orchestrator import lineage_memory

    cwd = str(tmp_path / "o")
    job_dir = str(tmp_path / "jobs" / "custody02")
    await mounts.save_mount(actions.pool, job_dir=job_dir, agent_id="agent:custodytest2-vii",
                            project="osiris", cwd=cwd, model=None, session_key="k:custody2")
    # THE CONFIRMED-IDENTITY GATE (law 2): same reasoning as the archive test above.
    # this object must genuinely predate the mount() call under test.
    await actions.create_or_find_object("Agent", "agent:custodytest2-vii", "test")

    fake_result = lineage_memory.MemoryCustodyResult(
        action="migration_needed", path=str(tmp_path / "memory"))
    monkeypatch.setattr(
        lineage_memory, "ensure_lineage_memory_custody",
        lambda cwd, root: fake_result)
    stamp_calls: list[tuple[str, str]] = []
    monkeypatch.setattr(
        lineage_memory, "stamp_lineage_sentinel",
        lambda cwd, root: stamp_calls.append((cwd, root)))

    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=cwd, job_dir=job_dir)
    finally:
        srv._pool = saved_pool

    assert fake_result.path is not None and fake_result.path in out["memory_migration_needed"]
    assert "prior_lineage_memory_archived" not in out
    assert stamp_calls == []  # never stamped over unreviewed pre-existing content

    obj_id = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE type='Agent' AND canonical=$1", "agent:custodytest2-vii")
    row = await actions.pool.fetchrow(
        "SELECT 1 FROM current_assertions WHERE object_id=$1 AND name='archived_memory'",
        obj_id)
    assert row is None  # nothing was archived, so nothing was recorded


async def test_mount_never_runs_lineage_memory_custody_for_a_genuine_visitor(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A visitor mints no Agent object at all (test_mount_never_mints_a_genuine_visitor,
    above), there is nothing to attribute custody to, so the filesystem check must
    never even run."""
    from src import mcp_server as srv
    from src.orchestrator import lineage_memory

    called = False

    def _spy(cwd: str, root: str) -> lineage_memory.MemoryCustodyResult:
        nonlocal called
        called = True
        return lineage_memory.MemoryCustodyResult(action="noop")

    monkeypatch.setattr(lineage_memory, "ensure_lineage_memory_custody", _spy)

    job_dir = str(tmp_path / "jobs" / "custody03")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "stranger-repo"), job_dir=job_dir)
    finally:
        srv._pool = saved_pool

    assert "visitor" in out
    assert called is False


# ═══ the per-agent harness signal ═════════════════════

def test_infer_harness_reads_the_anchor_shape() -> None:
    from src.mcp_server import _infer_harness

    assert _infer_harness(None, "/home/x/.claude/jobs/abc123") == "claude-code"
    assert _infer_harness("/home/x/code/widget", "/home/x/.claude/jobs/abc123") \
        == "claude-code"
    assert _infer_harness(None, "/home/x/.dsh/sessions/--home-x-code-widget") == "dsh"
    assert _infer_harness("/home/x/.osiris/seats/workerah/.crush", None) == "crush"
    assert _infer_harness("/home/x/code/widget/.crush", None) == "crush"


def test_infer_harness_falls_back_to_the_box_resolved_adapter_when_ambiguous(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.mcp_server import _infer_harness
    from src.orchestrator import harness_process

    class _FakeAdapter:
        name = "crush"

    monkeypatch.setattr(
        harness_process, "resolve_process_adapter", lambda *a, **k: _FakeAdapter())
    assert _infer_harness(None, None) == "crush"
    assert _infer_harness("/home/x/code/widget", "/tmp/nothing-recognizable") == "crush"


async def test_mount_stamps_the_harness_property(actions: Actions, tmp_path: Path) -> None:
    """A bare/unbound mount is a VISITOR (registry row only, no Agent object minted,
    see the visitor branch above); the harness stamp only ever applies to a
    REGISTERED mount, so this seeds a bound mount first (same precedent as
    test_mount_tool_honors_a_bound_seat) to reach that branch."""
    from src import mcp_server as srv

    job_dir = str(tmp_path / ".claude" / "jobs" / "cafe0001")
    await mounts.save_mount(
        actions.pool, job_dir=job_dir, agent_id="agent:cafe0001-i",
        project="osiris", cwd=str(tmp_path / "o"), model=None,
        session_key="whisper:cafe0001")
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.mount(cwd=str(tmp_path / "o"), job_dir=job_dir)
    finally:
        srv._pool = saved_pool
    assert out.get("error") is None
    assert out["agent"] == "agent:cafe0001-i"
    harness = await actions.pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o "
        "ON o.id = a.object_id WHERE o.canonical=$1 AND a.name='harness'",
        out["agent"])
    assert harness == "claude-code"


async def test_harness_backfill_heartbeat_stamps_an_unstamped_live_mount(
    actions: Actions,
) -> None:
    from types import SimpleNamespace

    from src.workers.arq_worker import harness_backfill_heartbeat

    agent_id = "agent:backfill01"
    await actions.create_or_find_object("Agent", agent_id, agent_id)
    job_dir = "/home/x/.claude/jobs/backfill01"
    await mounts.save_mount(
        actions.pool, job_dir=job_dir, agent_id=agent_id, project="osiris",
        cwd="/home/x/code/widget", model=None, session_key="backfill01")

    ctx = {"cascade": SimpleNamespace(actions=actions)}
    stamped = await harness_backfill_heartbeat(ctx)
    assert stamped == 1

    harness = await actions.pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o "
        "ON o.id = a.object_id WHERE o.canonical=$1 AND a.name='harness'", agent_id)
    assert harness == "claude-code"

    # a second run finds nothing left to stamp
    again = await harness_backfill_heartbeat(ctx)
    assert again == 0


async def test_harness_backfill_heartbeat_never_touches_an_already_stamped_agent(
    actions: Actions,
) -> None:
    from types import SimpleNamespace

    from src.parsers.base import EvidenceClass
    from src.workers.arq_worker import harness_backfill_heartbeat

    agent_id = "agent:backfill02"
    obj = await actions.create_or_find_object("Agent", agent_id, agent_id)
    await actions.assert_property(
        obj, "harness", "crush", agent_id, datetime.now(UTC), 0.9,
        evidence_class=EvidenceClass.SELF_DECLARED.value)
    await mounts.save_mount(
        actions.pool, job_dir="/home/x/.claude/jobs/backfill02", agent_id=agent_id,
        project="osiris", cwd="/home/x/code/widget", model=None,
        session_key="backfill02")

    ctx = {"cascade": SimpleNamespace(actions=actions)}
    assert await harness_backfill_heartbeat(ctx) == 0
    harness = await actions.pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o "
        "ON o.id = a.object_id WHERE o.canonical=$1 AND a.name='harness'", agent_id)
    assert harness == "crush"  # untouched, never overwritten


# ═══ pulse_mount + registry_census's pulse_live, piece 3 ("VENDOR-
# NEUTRAL DOOR"): a harness-neutral liveness refresh, and the census-side population it
# feeds, kept DISTINCT from the Claude-only census `matched` set (guard #3) ═══

async def test_pulse_mount_refreshes_only_the_callers_own_rows(actions: Actions) -> None:
    """Guard #1: no `target` param, by construction, touches ONLY the given agent_id's
    own rows, never another mind's, even one mounted at the exact same instant."""
    p = actions.pool
    stale = datetime.now(UTC) - timedelta(minutes=10)
    await p.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd, mounted_at, last_seen) "
        "VALUES ('/j/mine', 'agent:pulseme01', 'z', '/z', $1, $1)", stale)
    await p.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd, mounted_at, last_seen) "
        "VALUES ('/j/other', 'agent:pulseother1', 'z', '/z', $1, $1)", stale)

    out = await mounts.pulse_mount(p, agent_id="agent:pulseme01")

    assert out["agent"] == "agent:pulseme01"
    assert out["touched"] == 1
    mine = await p.fetchval("SELECT last_seen FROM agent_mounts WHERE job_dir='/j/mine'")
    other = await p.fetchval("SELECT last_seen FROM agent_mounts WHERE job_dir='/j/other'")
    assert mounts.is_live(mine)
    assert other == stale  # untouched, a different agent's row


async def test_pulse_mount_on_a_never_mounted_agent_is_a_legal_no_op(actions: Actions) -> None:
    out = await mounts.pulse_mount(actions.pool, agent_id="agent:neverseen01")
    assert out == {"agent": "agent:neverseen01", "touched": 0, "last_seen": None}


async def _stamp_harness(actions: Actions, agent_id: str, harness: str) -> None:
    obj = await actions.create_or_find_object("Agent", agent_id, agent_id)
    await actions.assert_property(
        obj, "harness", harness, agent_id, datetime.now(UTC), 0.9, evidence_class=_SD)


async def test_registry_census_reports_a_fresh_non_claude_pulse_as_pulse_live(
    actions: Actions,
) -> None:
    p = actions.pool
    await _stamp_harness(actions, "agent:glm00001", "crush")
    await mounts.save_mount(p, job_dir="/x/jobs/glm00001", agent_id="agent:glm00001",
                            project="osiris", cwd="/repo/osiris", model=None,
                            session_key="s1")

    out = await mounts.registry_census(p, agents_json=_fake_agents_json([]))

    assert out["pulse_live_count"] == 1
    assert out["pulse_live"][0]["agent_id"] == "agent:glm00001"
    # never conflated with the Claude-only census population
    assert out["matched"] == []


async def test_registry_census_excludes_a_stale_non_claude_pulse(actions: Actions) -> None:
    """Guard #2's own stricter window: 5 minutes, not the 15-minute mount-staleness
    window the Claude path rides on elsewhere, a pulse 6 minutes old does not count."""
    p = actions.pool
    await _stamp_harness(actions, "agent:glm00002", "crush")
    stale = datetime.now(UTC) - timedelta(minutes=6)
    await p.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd, mounted_at, last_seen) "
        "VALUES ('/x/jobs/glm00002', 'agent:glm00002', 'osiris', '/repo/osiris', $1, $1)",
        stale)

    out = await mounts.registry_census(p, agents_json=_fake_agents_json([]))

    assert out["pulse_live"] == []


async def test_registry_census_never_reports_a_claude_harness_as_pulse_live(
    actions: Actions,
) -> None:
    """A Claude session's own liveness is answered by the census alone, an agent
    stamped harness='claude-code' (or never stamped at all) never appears in
    `pulse_live`, even with a fresh mount row, so the two populations stay disjoint."""
    p = actions.pool
    await _stamp_harness(actions, "agent:cc0000001", "claude-code")
    await mounts.save_mount(p, job_dir="/x/jobs/cc0000001", agent_id="agent:cc0000001",
                            project="osiris", cwd="/repo/osiris", model=None,
                            session_key="s2")
    await mounts.save_mount(p, job_dir="/x/jobs/unstamped1", agent_id="agent:unstamped1",
                            project="osiris", cwd="/repo/osiris", model=None,
                            session_key="s3")

    out = await mounts.registry_census(p, agents_json=_fake_agents_json([]))

    assert out["pulse_live"] == []


# ═══ the pulse() MCP tool, self-scoped, no target param by construction (guard #1) ═══

class _PulseCtx:
    class request_context:  # noqa: N801
        request = None
        session = object()


async def test_mcp_pulse_refuses_unmounted(actions: Actions) -> None:
    from src import mcp_server as srv

    ctx = _PulseCtx()
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        out = await srv.pulse(ctx=ctx)
    finally:
        srv._pool = saved_pool
    assert "error" in out
    assert "mount first" in out["error"]


async def test_mcp_pulse_refreshes_only_the_mounted_callers_own_row(
    actions: Actions,
) -> None:
    from src import mcp_server as srv
    from src.orchestrator.agents import AgentIdentity

    stale = datetime.now(UTC) - timedelta(minutes=10)
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd, mounted_at, last_seen) "
        "VALUES ('/j/pulsemcp1', 'agent:pulsemcp01', 'z', '/z', $1, $1)", stale)
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd, mounted_at, last_seen) "
        "VALUES ('/j/pulsemcp2', 'agent:pulsemcp02', 'z', '/z', $1, $1)", stale)

    ctx = _PulseCtx()
    saved_pool = srv._pool
    srv._pool = actions.pool
    srv._agents[srv._conn_key(ctx)] = AgentIdentity(
        agent_id="agent:pulsemcp01", session="pulsemcpsession", project="z",
        model=None, cwd=None)
    try:
        out = await srv.pulse(ctx=ctx)
    finally:
        srv._pool = saved_pool
        srv._agents.pop(srv._conn_key(ctx), None)

    assert "error" not in out
    assert out["agent"] == "agent:pulsemcp01"
    assert out["touched"] == 1
    mine = await actions.pool.fetchval(
        "SELECT last_seen FROM agent_mounts WHERE job_dir='/j/pulsemcp1'")
    other = await actions.pool.fetchval(
        "SELECT last_seen FROM agent_mounts WHERE job_dir='/j/pulsemcp2'")
    assert mounts.is_live(mine)
    assert other == stale  # a different agent's row, untouched


async def test_sweep_ghost_doors_spares_a_seat_holder_and_a_working_transcript(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The census cannot see every living session (a holder working under a cwd or project
    label it does not match reads as bodyless), so the ghost rule must not act on that
    silence for an agent that holds a seat or whose transcript was written inside the door
    window; a bodyless row with neither is still the killed tab's leak."""
    from src.config import settings as settings_mod
    from src.orchestrator.seats import bind_holder, ensure_seat

    class _FakeSettings:
        osiris_transcripts = str(tmp_path / "projects")

    p = actions.pool
    transcripts = tmp_path / "projects" / "-some-cwd"
    transcripts.mkdir(parents=True)
    monkeypatch.setattr(settings_mod, "get_settings", lambda: _FakeSettings())
    mounts._transcript_index_cache.clear()

    seat = await ensure_seat(actions, house="osiris", handle="Sweepholder", source="test")
    await actions.create_or_find_object("Agent", "agent:holderone", "test")
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id="agent:holderone",
                      source="test")
    await actions.create_or_find_object("Agent", "agent:writerone", "test")
    await actions.create_or_find_object("Agent", "agent:ghostone", "test")
    (transcripts / "writeron-0000-4000-8000-000000000000.jsonl").write_text("{}\n")

    for jd, agent in (("/x/jobs/holderon", "agent:holderone"),
                      ("/x/jobs/writeron", "agent:writerone"),
                      ("/x/jobs/ghostone", "agent:ghostone")):
        await mounts.save_mount(p, job_dir=jd, agent_id=agent, project="elsewhere",
                                cwd="/r/elsewhere", model=None, session_key=None)
    await p.execute("UPDATE agent_mounts SET last_seen = now() - interval '5 minutes'")
    released = await mounts.sweep_ghost_doors(
        actions, body_cwds=set(), body_projects=set(), actor="test")
    assert released == 1
    left = {r["job_dir"] for r in await p.fetch("SELECT job_dir FROM agent_mounts")}
    assert left == {"/x/jobs/holderon", "/x/jobs/writeron"}


async def test_a_slow_fleet_logs_which_probe_was_slow(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """fleet() is a chain of best-effort probes (OS scans, registry census, landing audit,
    occupancy...). A call past a second logs the step times, slowest first, so a 6 s average
    can be pinned on one probe; a fast call logs nothing."""
    import logging
    import time

    from src import mcp_server as srv
    from src.orchestrator import census

    real = census.live_bodies

    def slow_scan() -> Any:
        time.sleep(1.1)
        return real()

    monkeypatch.setattr(census, "live_bodies", slow_scan)
    saved_pool = srv._pool
    srv._pool = actions.pool
    try:
        with caplog.at_level(logging.INFO, logger="osiris.mcp"):
            await srv.fleet()
        slow = [r.getMessage() for r in caplog.records if r.getMessage().startswith("fleet ")]
        assert len(slow) == 1 and "live_bodies=" in slow[0]   # the slow probe is named
        took = [int(w.split("=")[1]) for w in slow[0].split("steps (ms): ")[1].split(", ")]
        assert took == sorted(took, reverse=True)           # slowest first, whoever that is

        caplog.clear()
        monkeypatch.setattr(census, "live_bodies", real)
        # a fast call logs nothing: the line is moved far off, so a crowded computer that is slow
        # for other reasons cannot fail this
        monkeypatch.setattr(srv, "_FLEET_SLOW_SECS", 120.0)
        with caplog.at_level(logging.INFO, logger="osiris.mcp"):
            await srv.fleet()
        assert not [r for r in caplog.records if r.getMessage().startswith("fleet ")]
    finally:
        srv._pool = saved_pool


async def test_agents_live_equals_agent_liveness_for_every_way_a_holder_can_read_live(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`agents_live` is `agent_liveness(...)["live"]` for many holders with each read done once
    (fleet_occupancy paid ~25 ms per seat for it, 0.9 s of a fleet() call). It must give the SAME
    answer for every shape: a fresh mount, a stale mount, a mount on another generation of the
    lineage, a stale mount with a fresh or an old transcript behind an anchor sid, a session-derived
    id with and without a transcript, and an agent nothing is known about."""
    import os
    import time as time_mod

    from src.config import settings as settings_mod

    class _FakeSettings:
        osiris_transcripts = str(tmp_path)

    monkeypatch.setattr(settings_mod, "get_settings", lambda: _FakeSettings())
    mounts._transcript_index_cache.clear()
    proj = tmp_path / "-proj"
    proj.mkdir()

    async def mount(agent_id: str, *, stale: bool = False) -> None:
        await mounts.save_mount(actions.pool, job_dir=f"/jobs/{agent_id[-10:]}", agent_id=agent_id,
                         project="p", cwd="/w", model="m", session_key=None)
        if stale:
            await actions.pool.execute(
                "UPDATE agent_mounts SET last_seen = now() - interval '1 day' WHERE agent_id=$1",
                agent_id)

    async def anchor(agent_id: str, sid: str) -> None:
        a = await actions.create_or_find_object("Agent", agent_id, "test")
        await actions.assert_property(a, f"anchor_sid:{sid[:8]}", sid, "test",
                                      datetime.now(UTC), 0.9, evidence_class=_SD)

    def transcript(sid: str, *, age_s: int = 0) -> None:
        path = proj / f"{sid}.jsonl"
        path.write_text("{}\n")
        if age_s:
            past = time_mod.time() - age_s
            os.utime(path, (past, past))

    holders = ["agent:liveone01", "agent:stale0002", "agent:wide0003", "agent:wide0004-ii",
               "agent:anchfresh5", "agent:anchold006", "agent:c0ffee11", "agent:deadbe22",
               "agent:nothing007", "agent:wide0004"]
    await actions.create_or_find_object("Agent", "agent:nothing007", "test")
    await mount("agent:liveone01")
    await mount("agent:stale0002", stale=True)
    await mount("agent:wide0003-ii")           # the holder wears the older label of the lineage
    await mount("agent:wide0004-ii")           # and the reverse: the mount wears a newer one
    await anchor("agent:anchfresh5", "aaaa1111-0000-4000-8000-000000000001")
    transcript("aaaa1111-0000-4000-8000-000000000001")
    await anchor("agent:anchold006", "bbbb2222-0000-4000-8000-000000000002")
    transcript("bbbb2222-0000-4000-8000-000000000002", age_s=86400)
    await actions.create_or_find_object("Agent", "agent:c0ffee11", "test")
    transcript("c0ffee11-0000-4000-8000-000000000003")      # session-derived, fresh transcript
    await actions.create_or_find_object("Agent", "agent:deadbe22", "test")  # derived, none
    mounts._transcript_index_cache.clear()

    one_by_one = {h: (await mounts.agent_liveness(actions.pool, h))["live"] for h in holders}
    mounts._transcript_index_cache.clear()
    in_bulk = await mounts.agents_live(actions.pool, holders)

    assert in_bulk == one_by_one
    # the interesting answers really are both ways
    assert one_by_one["agent:liveone01"] and one_by_one["agent:wide0003"]
    assert one_by_one["agent:anchfresh5"] and one_by_one["agent:c0ffee11"]
    assert not one_by_one["agent:stale0002"] and not one_by_one["agent:anchold006"]
    assert not one_by_one["agent:nothing007"] and not one_by_one["agent:deadbe22"]
    assert await mounts.agents_live(actions.pool, []) == {}
    mounts._transcript_index_cache.clear()
