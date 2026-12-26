"""THE BOOT COMPILER: standing orders as a compiled
artifact. Pure marker/version logic first, then the four sources against a real graph,
then reissue_office's three acceptance tests: a fresh compiled mint carries the ordered
checklist, a reissue on a hand-mutated seat preserves everything outside the managed
section byte-for-byte, and a mangled marker refuses loudly rather than guessing.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path

from src.actions.core import Actions
from src.orchestrator.boot_compiler import (
    MarkerError,
    _armed_practices,
    _has_any_markers,
    _mirror_agents_md,
    _open_drift_nudges,
    _practice_block,
    apply_boot_drift_nudge_sweep,
    boot_drift_gaps,
    boot_rollout_gap_notes,
    boot_rollout_gaps,
    compile_managed_body,
    derive_role,
    drift_nudge_summary,
    establish_call,
    locate_managed_section,
    migrate_identity_to_charter,
    reissue_call,
    reissue_office,
    scaffold_boot_file,
    sweep_stacked_office_headers,
    template_version,
    wrap_managed,
)
from src.orchestrator.capture import (
    _witness_link,
    amend_practice,
    record_decision,
    record_practice,
    refute_practice,
)
from src.orchestrator.compositions import _props
from src.orchestrator.mintseat import mint_seat
from src.orchestrator.seats import bind_seat_tree, ensure_seat, peer_seats

# ═══════════ PURE: version + marker location ═══════════


def test_template_version_is_deterministic() -> None:
    assert template_version() == template_version()
    assert len(template_version()) == 12


def test_wrap_and_locate_round_trip() -> None:
    wrapped = wrap_managed("hello world", "abc123")
    text = "before\n" + wrapped + "after\n"
    b_start, b_end, e_start, e_end, version = locate_managed_section(text)
    assert version == "abc123"
    assert text[b_end:e_start] == "\nhello world\n"
    assert text[:b_start] == "before\n"
    assert text[e_end:] == "\nafter\n"


def test_has_any_markers_pure() -> None:
    assert _has_any_markers("plain text") is False
    assert _has_any_markers(wrap_managed("x", "v1")) is True
    assert _has_any_markers("<!-- osiris:compiled:begin v=v1 -->") is True
    assert _has_any_markers("<!-- osiris:compiled:end -->") is True


def test_locate_managed_section_refuses_when_none_found() -> None:
    try:
        locate_managed_section("no markers here at all")
        raise AssertionError("expected MarkerError")
    except MarkerError as exc:
        assert "never been compiled" in str(exc)


def test_locate_managed_section_refuses_duplicate_begin() -> None:
    text = (wrap_managed("a", "v1") + "\n"
            + "<!-- osiris:compiled:begin v=v2 -->\n")
    try:
        locate_managed_section(text)
        raise AssertionError("expected MarkerError")
    except MarkerError as exc:
        assert "2 BEGIN markers" in str(exc)


def test_locate_managed_section_refuses_duplicate_end() -> None:
    text = wrap_managed("a", "v1") + "<!-- osiris:compiled:end -->\n"
    try:
        locate_managed_section(text)
        raise AssertionError("expected MarkerError")
    except MarkerError as exc:
        assert "2 END markers" in str(exc)


def test_locate_managed_section_refuses_an_orphan_begin() -> None:
    text = "<!-- osiris:compiled:begin v=v1 -->\nno end here\n"
    try:
        locate_managed_section(text)
        raise AssertionError("expected MarkerError")
    except MarkerError as exc:
        assert "no matching END" in str(exc)


def test_locate_managed_section_refuses_an_orphan_end() -> None:
    text = "no begin here\n<!-- osiris:compiled:end -->\n"
    try:
        locate_managed_section(text)
        raise AssertionError("expected MarkerError")
    except MarkerError as exc:
        assert "no matching BEGIN" in str(exc)


def test_locate_managed_section_refuses_end_before_begin() -> None:
    text = ("<!-- osiris:compiled:end -->\n"
            "<!-- osiris:compiled:begin v=v1 -->\nbody\n")
    try:
        locate_managed_section(text)
        raise AssertionError("expected MarkerError")
    except MarkerError as exc:
        assert "before its BEGIN" in str(exc)


# ═══════════ derive_role + practice arming, against a real graph ═══════════


async def test_derive_role_worker_vs_coordinator(actions: Actions) -> None:
    coordinator = (await ensure_seat(actions, house="bctest", handle="BCBoss",
                                     source="test"))["seat_id"]
    worker_seat_id = (await ensure_seat(actions, house="bctest", handle="BCWorker",
                                        source="test"))["seat_id"]
    worker_obj = await actions.create_or_find_object("Seat", worker_seat_id, "test")
    coord_obj = await actions.create_or_find_object("Seat", coordinator, "test")
    await actions.create_link(worker_obj, coord_obj, "managed_by", "test",
                              datetime.now(UTC), 0.9, evidence_class="self_declared")

    assert await derive_role(actions.pool, coordinator) == "coordinator"
    assert await derive_role(actions.pool, worker_seat_id) == "worker"


async def test_armed_practices_caps_at_top_n_by_confirmed(actions: Actions) -> None:
    # a pool of distinct decisions to witness with: witnesses is idempotent per
    # (practice, evidence) pair, so distinguishing confirmed counts needs distinct
    # evidence objects, not repeated calls against the same one
    evidence = [await record_decision(actions, f"boot-compiler cap-test witness {i}")
                for i in range(7)]
    ids = []
    for i in range(7):
        pid = await record_practice(actions, f"boot compiler cap-test lesson number {i}")
        ids.append(pid)
        for e in evidence[:7 - i]:  # lesson 0 gets the most witnesses, lesson 6 the fewest
            await _witness_link(actions, pid, e, "test", datetime.now(UTC))

    armed = await _armed_practices(actions.pool, "coordinator", limit=5)
    assert len(armed) == 5
    statements = [p["statement"] for p in armed]
    # the 5 HIGHEST-witnessed lessons (0-4) survive the cap; 5 and 6 are dropped
    for i in range(5):
        assert f"boot compiler cap-test lesson number {i}" in statements
    assert "boot compiler cap-test lesson number 5" not in statements
    assert "boot compiler cap-test lesson number 6" not in statements
    assert [p["confirmed"] for p in armed] == sorted(
        (p["confirmed"] for p in armed), reverse=True)


async def test_armed_practices_excludes_refuted_and_filters_by_role_surface(
    actions: Actions,
) -> None:
    d = await record_decision(actions, "boot-compiler role-filter witness")
    dead = await record_practice(actions, "boot compiler refuted lesson never arms")
    await _witness_link(actions, dead, d, "test", datetime.now(UTC))
    await refute_practice(actions, str(dead), killed_by=str(d))
    # role-tagged practices
    await record_practice(actions, "boot compiler coordinator-only lesson",
                          surface="coordinator")
    await record_practice(actions, "boot compiler worker-only lesson", surface="worker")
    # a domain-tagged practice (BlindSpot vocabulary, NOT a role): must arm for both
    await record_practice(actions, "boot compiler deploy domain lesson", surface="deploy")

    worker_armed = await _armed_practices(actions.pool, "worker", limit=20)
    coord_armed = await _armed_practices(actions.pool, "coordinator", limit=20)

    worker_statements = {p["statement"] for p in worker_armed}
    coord_statements = {p["statement"] for p in coord_armed}
    assert "boot compiler refuted lesson never arms" not in worker_statements
    assert "boot compiler refuted lesson never arms" not in coord_statements
    assert "boot compiler worker-only lesson" in worker_statements
    assert "boot compiler worker-only lesson" not in coord_statements
    assert "boot compiler coordinator-only lesson" in coord_statements
    assert "boot compiler coordinator-only lesson" not in worker_statements
    assert "boot compiler deploy domain lesson" in worker_statements
    assert "boot compiler deploy domain lesson" in coord_statements


async def test_armed_practices_surfaces_latest_amendment(actions: Actions) -> None:
    # a self-corrected practice's `statement` never changes (amend_
    # practice's own idempotency-key law); its amendment must still reach the render.
    d = await record_decision(actions, "boot-compiler amendment-surface witness")
    unamended = await record_practice(actions, "boot compiler lesson with no amendment")
    amended = await record_practice(actions, "boot compiler lesson later corrected")
    await _witness_link(actions, unamended, d, "test", datetime.now(UTC))
    await _witness_link(actions, amended, d, "test", datetime.now(UTC))
    await amend_practice(actions, str(amended), "first correction", source="test")
    await amend_practice(actions, str(amended), "second, newer correction", source="test")

    armed = await _armed_practices(actions.pool, "coordinator", limit=20)
    by_statement = {p["statement"]: p for p in armed}
    assert by_statement["boot compiler lesson with no amendment"]["latest_amendment"] is None
    # newest amendment wins (observed_at DESC), not the first one written
    assert (by_statement["boot compiler lesson later corrected"]["latest_amendment"]
            == "second, newer correction")


async def test_practice_block_renders_amendment_inline(actions: Actions) -> None:
    d = await record_decision(actions, "boot-compiler practice-block amendment witness")
    amended = await record_practice(actions, "boot compiler practice-block corrected lesson")
    await _witness_link(actions, amended, d, "test", datetime.now(UTC))
    await amend_practice(actions, str(amended), "the corrected guidance", source="test")

    block = await _practice_block(actions.pool, "coordinator")
    assert "boot compiler practice-block corrected lesson" in block
    assert "AMENDED: the corrected guidance" in block


async def test_practice_block_truncates_a_long_amendment(actions: Actions) -> None:
    d = await record_decision(actions, "boot-compiler practice-block long-amendment witness")
    amended = await record_practice(actions, "boot compiler practice-block long-corrected lesson")
    await _witness_link(actions, amended, d, "test", datetime.now(UTC))
    long_amendment = "x" * 500
    await amend_practice(actions, str(amended), long_amendment, source="test")

    block = await _practice_block(actions.pool, "coordinator")
    assert long_amendment not in block
    assert "x" * 200 + "…" in block


# ═══════════ compile_managed_body: worker vs coordinator shape ═══════════


async def test_compile_managed_body_worker_has_gates_coordinator_does_not(
    actions: Actions,
) -> None:
    coordinator = (await ensure_seat(actions, house="cbtest2", handle="CBBoss",
                                     source="test"))["seat_id"]
    worker_seat_id = (await ensure_seat(actions, house="cbtest2", handle="CBWorker",
                                        source="test"))["seat_id"]

    worker_body = await compile_managed_body(
        actions, seat_id=worker_seat_id, handle="CBWorker", house="cbtest2",
        office="/tmp/cbworker", seat_line=" — durable identity `x`.",
        charter_block="You govern: none.", peer_block="\n",
        role="worker", manager_seat_id=coordinator)
    coord_body = await compile_managed_body(
        actions, seat_id=coordinator, handle="CBBoss", house="cbtest2",
        office="/tmp/cbboss", seat_line=" — durable identity `y`.",
        charter_block="You govern: none.", peer_block="\n", role="coordinator")

    assert "Checks before you hand in" in worker_body
    assert "The review loop" in worker_body
    assert "Your role: WORKER" in worker_body
    assert "Checks before you hand in" not in coord_body
    assert "Your role: COORDINATOR" in coord_body
    assert "How work reaches you" in coord_body


# ═══ "## Your team": promote writes the bond down, this writes it up ═══


async def test_compile_managed_body_coordinator_names_its_team_by_handle_and_project(
    actions: Actions,
) -> None:
    from src.orchestrator.charter import set_charter
    from src.orchestrator.seats import attach_seat

    coordinator = (await ensure_seat(actions, house="teamhouse", handle="TeamBoss",
                                     source="test"))["seat_id"]
    worker_a = (await ensure_seat(actions, house="teamhouse", handle="TeamWorkerA",
                                  source="test"))["seat_id"]
    worker_b = (await ensure_seat(actions, house="teamhouse", handle="TeamWorkerB",
                                  source="test"))["seat_id"]
    await actions.create_or_find_object(
        "SoftwareProject", "repo:team-proj-a", "test")
    await set_charter(actions, worker_a, ["team-proj-a"], actor="agent:test")
    await attach_seat(actions, worker_a, coordinator, evidence="test", actor="agent:test")
    await attach_seat(actions, worker_b, coordinator, evidence="test", actor="agent:test")

    body = await compile_managed_body(
        actions, seat_id=coordinator, handle="TeamBoss", house="teamhouse",
        office="/tmp/teamboss", seat_line=" — durable identity `x`.",
        charter_block="You govern: none.", peer_block="\n", role="coordinator")

    assert "## Your team" in body
    assert f"**TeamWorkerA** ({worker_a}): governs `team-proj-a`" in body
    assert f"**TeamWorkerB** ({worker_b}): governs no charter yet" in body


async def test_compile_managed_body_coordinator_with_no_team_has_no_team_section(
    actions: Actions,
) -> None:
    coordinator = (await ensure_seat(actions, house="noteamhouse", handle="NoTeamBoss",
                                     source="test"))["seat_id"]

    body = await compile_managed_body(
        actions, seat_id=coordinator, handle="NoTeamBoss", house="noteamhouse",
        office="/tmp/noteamboss", seat_line=" — durable identity `x`.",
        charter_block="You govern: none.", peer_block="\n", role="coordinator")

    assert "## Your team" not in body


# ═══════════ reissue_office: the three acceptance tests ═══════════


async def test_fresh_mint_carries_the_ordered_first_breath_checklist(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE WAKE CONTRACT as the compiler's acceptance test: a fresh compiled
    mint still guides a new mind through mount -> claim_name -> orient() -> report, the
    exact ordered-checklist form a past incident proved matters."""
    await ensure_seat(actions, house="wakehouse", handle="WakeBoss", source="test")
    out = await mint_seat(actions, manager="WakeBoss", handle="WakeWorker",
                          office_root=tmp_path / "seats", actor="agent:test")
    orders = (tmp_path / "seats" / "wakeworker" / "CLAUDE.md").read_text()
    assert "First breath, in order" in orders
    assert "1. `mount(cwd=" in orders
    assert "claim_name('WakeWorker')" in orders
    assert "orient()" in orders
    assert "report for duty" in orders or "send(to_agent=" in orders
    assert "<!-- osiris:compiled:begin v=" in orders
    assert "<!-- osiris:compiled:end -->" in orders
    assert out["office"]["standing_orders"] == "written"


# ═══════════ VENDOR-NEUTRAL: AGENTS.md, Crush's own default project-context file ══════


async def test_fresh_mint_writes_agents_md_identical_to_claude_md(
    actions: Actions, tmp_path: Path,
) -> None:
    """A fresh scaffold writes AGENTS.md (Crush's own default
    per-project context file, https://raw.githubusercontent.com/charmbracelet/crush/
    v0.85.0/README.md "### Initialization") alongside CLAUDE.md, same wrapped content,
    so a Crush session in this same office gets the identical compiled standing orders."""
    await ensure_seat(actions, house="vnhouse", handle="VnBoss", source="test")
    out = await mint_seat(actions, manager="VnBoss", handle="VnWorker",
                          office_root=tmp_path / "seats", actor="agent:test")
    office = tmp_path / "seats" / "vnworker"
    claude_text = (office / "CLAUDE.md").read_text()
    agents_text = (office / "AGENTS.md").read_text()
    assert claude_text == agents_text
    assert "<!-- osiris:compiled:begin v=" in agents_text
    assert out["office"]["agents_md"] == "written"


async def test_scaffold_never_overwrites_a_pre_existing_file_on_either_side(
    actions: Actions, tmp_path: Path,
) -> None:
    """AGENTS.md's own existence is checked INDEPENDENTLY of CLAUDE.md's. A hand-grown
    AGENTS.md (a real `crush init` run's own output, say) is left in place exactly as a
    hand-grown CLAUDE.md already is, and vice versa."""
    await ensure_seat(actions, house="vnhouse2", handle="VnBoss2", source="test")
    office = tmp_path / "seats" / "vnworker2"
    office.mkdir(parents=True)
    hand_grown = "# Hand-written by crush init\nSome real project context.\n"
    (office / "AGENTS.md").write_text(hand_grown)
    out = await mint_seat(actions, manager="VnBoss2", handle="VnWorker2",
                          office_root=tmp_path / "seats", actor="agent:test")
    assert (office / "AGENTS.md").read_text() == hand_grown  # untouched
    assert out["office"]["agents_md"].startswith("left in place")
    assert out["office"]["standing_orders"] == "written"  # CLAUDE.md still scaffolded
    assert "<!-- osiris:compiled:begin v=" in (office / "CLAUDE.md").read_text()


def test_scaffold_boot_file_writes_only_when_absent(tmp_path: Path) -> None:
    path = tmp_path / "AGENTS.md"
    state = scaffold_boot_file(path, "compiled content\n", label="a file")
    assert state == "written"
    assert path.read_text() == "compiled content\n"
    state2 = scaffold_boot_file(path, "different content\n", label="a file")
    assert state2 == "left in place: the office already has a file"
    assert path.read_text() == "compiled content\n"  # untouched, never overwritten


async def test_reissue_recompiles_agents_md_identically_to_claude_md(
    actions: Actions, tmp_path: Path,
) -> None:
    """reissue_office's own recompile mirrors into AGENTS.md too: same content, same
    marker-safety discipline, a hand-written span outside AGENTS.md's own markers
    survives exactly as CLAUDE.md's already does."""
    await ensure_seat(actions, house="vnhouse3", handle="VnBoss3", source="test")
    minted = await mint_seat(actions, manager="VnBoss3", handle="VnWorker3",
                             office_root=tmp_path / "seats", actor="agent:test")
    seat_id = minted["seat_id"]
    office = tmp_path / "seats" / "vnworker3"
    agents_path = office / "AGENTS.md"
    narrative = "\n## Project notes\nSome hand-written context for Crush.\n"
    agents_path.write_text(agents_path.read_text() + narrative)

    peer = (await ensure_seat(actions, house="vnhouse3", handle="VnPeer3",
                              source="test"))["seat_id"]
    await peer_seats(actions, seat_id, peer, because="test peer bond for reissue",
                     actor="agent:test")
    out = await reissue_office(actions, seat_id=seat_id,
                               because="peer bond landed, recompiling", actor="agent:test")
    assert out["changed"] is True
    assert out["agents_md"]["changed"] is True
    claude_text = (office / "CLAUDE.md").read_text()
    agents_text = agents_path.read_text()
    assert agents_text.endswith(narrative)  # hand-written span survived
    assert "peered with **VnPeer3**" in agents_text
    # the compiled span itself (everything but AGENTS.md's own extra narrative) matches
    assert claude_text == agents_text[:len(agents_text) - len(narrative)]


async def test_mirror_agents_md_writes_fresh_when_missing(tmp_path: Path) -> None:
    office = tmp_path / "office"
    office.mkdir()
    wrapped = "<!-- osiris:compiled:begin v=abc -->\nbody\n<!-- osiris:compiled:end -->\n"
    out = await _mirror_agents_md(office, wrapped, adopt=False, handle="Test")
    assert out["changed"] is True
    assert (office / "AGENTS.md").read_text() == wrapped


async def test_mirror_agents_md_reports_a_soft_error_never_raises_on_malformed_markers(
    tmp_path: Path,
) -> None:
    """A malformed pre-existing AGENTS.md must never block the caller's own successful
    CLAUDE.md reissue: reported inline, softly, never raised."""
    office = tmp_path / "office"
    office.mkdir()
    (office / "AGENTS.md").write_text("<!-- osiris:compiled:begin v=rogue -->\nstray\n")
    wrapped = "<!-- osiris:compiled:begin v=abc -->\nbody\n<!-- osiris:compiled:end -->\n"
    out = await _mirror_agents_md(office, wrapped, adopt=False, handle="Test")
    assert out["changed"] is False
    assert "error" in out


async def test_reissue_preserves_hand_written_content_outside_the_managed_section(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE NEVER-CLOBBER BOUNDARY's real test: a seat that organically accumulated
    hand-composed content post-mint (a "WHY YOU EXIST" narrative added by hand is the real
    precedent) keeps that content byte-for-byte across a reissue, while a live fact that
    changed AFTER mint (a peer bond, the exact gap a past fix named) now reaches
    the file for the first time."""
    await ensure_seat(actions, house="reissuehouse", handle="ReissueBoss", source="test")
    minted = await mint_seat(actions, manager="ReissueBoss", handle="ReissueWorker",
                             office_root=tmp_path / "seats", actor="agent:test")
    seat_id = minted["seat_id"]
    orders_path = tmp_path / "seats" / "reissueworker" / "CLAUDE.md"

    narrative = "\n## WHY YOU EXIST\nThis seat was minted for a very specific reason.\n"
    orders_path.write_text(orders_path.read_text() + narrative)
    before_edit = orders_path.read_text()
    assert before_edit.endswith(narrative)

    peer = (await ensure_seat(actions, house="reissuehouse", handle="ReissuePeer",
                              source="test"))["seat_id"]
    await peer_seats(actions, seat_id, peer, because="test peer bond for reissue",
                     actor="agent:test")

    out = await reissue_office(actions, seat_id=seat_id,
                               because="peer bond landed, recompiling", actor="agent:test")
    assert out["changed"] is True
    after = orders_path.read_text()
    assert after.endswith(narrative)  # the hand-written narrative survived, untouched
    assert "## Peer" in after
    assert "peered with **ReissuePeer**" in after
    assert "<!-- osiris:compiled:begin v=" in after
    assert after.count("<!-- osiris:compiled:begin") == 1
    assert after.count("<!-- osiris:compiled:end") == 1


async def test_reissue_refuses_loudly_naming_the_seat_when_markers_are_mangled(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE REFUSAL IS THE BOUNDARY'S REAL TEETH:
    a hand-edit that duplicates a marker must never be silently guessed past, re-wrapped,
    or have a second section appended beside it."""
    await ensure_seat(actions, house="mangledhouse", handle="MangledBoss", source="test")
    minted = await mint_seat(actions, manager="MangledBoss", handle="MangledWorker",
                             office_root=tmp_path / "seats", actor="agent:test")
    seat_id = minted["seat_id"]
    orders_path = tmp_path / "seats" / "mangledworker" / "CLAUDE.md"
    mangled = orders_path.read_text() + "\n<!-- osiris:compiled:begin v=rogue -->\n"
    orders_path.write_text(mangled)

    out = await reissue_office(actions, seat_id=seat_id, because="attempted reissue",
                               actor="agent:test")
    assert "error" in out
    assert "MangledWorker" in out["error"]
    assert seat_id in out["error"]
    assert "2 BEGIN markers" in out["error"]
    assert orders_path.read_text() == mangled  # untouched, no guess, no rewrap


async def test_reissue_adopt_appends_a_managed_section_to_a_legacy_office(
    actions: Actions, tmp_path: Path,
) -> None:
    manager = (await ensure_seat(actions, house="adopthouse", handle="AdoptBoss",
                                 source="test"))["seat_id"]
    worker = await ensure_seat(actions, house="adopthouse", handle="AdoptWorker",
                               source="test")
    seat_id = worker["seat_id"]
    worker_obj = await actions.create_or_find_object("Seat", seat_id, "test")
    mgr_obj = await actions.create_or_find_object("Seat", manager, "test")
    await actions.create_link(worker_obj, mgr_obj, "managed_by", "test",
                              datetime.now(UTC), 0.9, evidence_class="self_declared")
    await actions.assert_property(worker_obj, "anchor_cwd",
                                  str(tmp_path / "legacy" / "adoptworker"), "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    office = tmp_path / "legacy" / "adoptworker"
    office.mkdir(parents=True)
    legacy_text = "# AdoptWorker's hand-written orders\nWritten by hand, long ago.\n"
    (office / "CLAUDE.md").write_text(legacy_text)

    out = await reissue_office(actions, seat_id=seat_id, because="first compile",
                               actor="agent:test", adopt=True)
    assert out["changed"] is True
    after = (office / "CLAUDE.md").read_text()
    assert after.startswith(legacy_text)
    assert "<!-- osiris:compiled:begin v=" in after

    again = await reissue_office(actions, seat_id=seat_id, because="second adopt attempt",
                                 actor="agent:test", adopt=True)
    assert "error" in again
    assert "already carries managed-section" in again["error"]


async def test_reissue_adopt_replaces_a_pre_existing_office_header_never_duplicates_it(
    actions: Actions, tmp_path: Path,
) -> None:
    """Real live specimens observed in production (one 116 lines with two headers,
    another 137 lines the same way): the OLD office already begins with the compiler's own
    header line (hand-written before the marker convention existed, or a prior adopt whose
    markers were later stripped by hand). adopt must REPLACE that old, unmarked section,
    never append a fresh one below it. One header, ever."""
    worker = await ensure_seat(actions, house="oldofficehouse", handle="OldOfficeSeat",
                               source="test")
    seat_id = worker["seat_id"]
    worker_obj = await actions.create_or_find_object("Seat", seat_id, "test")
    office = tmp_path / "oldoffice" / "oldofficeseat"
    office.mkdir(parents=True)
    await actions.assert_property(worker_obj, "anchor_cwd", str(office), "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    old_office_text = (
        "# OldOfficeSeat — seat office\n\n"
        "## Your charter\n"
        "Your charter was never formally declared — it lives only in prose. First "
        "act: `charter(repos=[...])`.\n")
    (office / "CLAUDE.md").write_text(old_office_text)

    out = await reissue_office(actions, seat_id=seat_id, because="adopting old office",
                               actor="agent:test", adopt=True)

    assert out["changed"] is True
    after = (office / "CLAUDE.md").read_text()
    assert after.count("# OldOfficeSeat - seat office") == 1
    assert "<!-- osiris:compiled:begin v=" in after


async def test_reissue_adopt_recognizes_the_new_hyphen_form_header_too(
    actions: Actions, tmp_path: Path,
) -> None:
    """house_law.md's line 1 now renders a hyphen, not an em dash; a hand-written or
    already-compiled office in that new shape must be recognized exactly like the
    legacy em-dash shape above, not treated as genuinely foreign content."""
    worker = await ensure_seat(actions, house="hyphenofficehouse", handle="HyphenOfficeSeat",
                               source="test")
    seat_id = worker["seat_id"]
    worker_obj = await actions.create_or_find_object("Seat", seat_id, "test")
    office = tmp_path / "hyphenoffice" / "hyphenofficeseat"
    office.mkdir(parents=True)
    await actions.assert_property(worker_obj, "anchor_cwd", str(office), "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    old_office_text = (
        "# HyphenOfficeSeat - seat office\n\n"
        "## Your charter\n"
        "Your charter was never formally declared — it lives only in prose. First "
        "act: `charter(repos=[...])`.\n")
    (office / "CLAUDE.md").write_text(old_office_text)

    out = await reissue_office(actions, seat_id=seat_id, because="adopting hyphen office",
                               actor="agent:test", adopt=True)

    assert out["changed"] is True
    after = (office / "CLAUDE.md").read_text()
    assert after.count("# HyphenOfficeSeat - seat office") == 1
    assert "<!-- osiris:compiled:begin v=" in after


async def test_reissue_adopt_self_heals_an_already_duplicated_office(
    actions: Actions, tmp_path: Path,
) -> None:
    """The office is ALREADY in the exact broken state (two headers, no markers, the
    same live shape seen in production). adopt must collapse it to one header, not three."""
    worker = await ensure_seat(actions, house="dupofficehouse", handle="DupOfficeSeat",
                               source="test")
    seat_id = worker["seat_id"]
    worker_obj = await actions.create_or_find_object("Seat", seat_id, "test")
    office = tmp_path / "dupoffice" / "dupofficeseat"
    office.mkdir(parents=True)
    await actions.assert_property(worker_obj, "anchor_cwd", str(office), "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    already_broken = (
        "# DupOfficeSeat — seat office\n\nFirst copy, hand-written long ago.\n\n"
        "# DupOfficeSeat — seat office\n\nSecond copy, a prior appending reissue.\n")
    (office / "CLAUDE.md").write_text(already_broken)

    out = await reissue_office(actions, seat_id=seat_id, because="self-heal",
                               actor="agent:test", adopt=True)

    assert out["changed"] is True
    after = (office / "CLAUDE.md").read_text()
    assert after.count("# DupOfficeSeat - seat office") == 1


async def test_reissue_adopt_self_heals_nebbercrackers_exact_live_shape(
    actions: Actions, tmp_path: Path,
) -> None:
    """The REAL live shape observed in production, not a simplified
    stand-in: well-formed markers ALREADY exist (from a historical adopt, back when
    adopt still blindly appended), and a duplicate hand-written header sits BEFORE
    them, case-mismatched from the compiled one below it ("# Nebtestseat" vs
    "# nebtestseat"). This is exactly why the header match must be case-insensitive
    AND why adopt must be allowed to proceed even though markers already exist,
    provided the duplicate it finds sits strictly before the marker span."""
    worker = await ensure_seat(actions, house="realshapehouse", handle="nebtestseat",
                               source="test")
    seat_id = worker["seat_id"]
    worker_obj = await actions.create_or_find_object("Seat", seat_id, "test")
    office = tmp_path / "realshape" / "nebtestseat"
    office.mkdir(parents=True)
    await actions.assert_property(worker_obj, "anchor_cwd", str(office), "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    live_shape = (
        "# Nebtestseat — seat office\n\n"
        "This is your OFFICE, not a code repo.\n\n"
        "## Who you are\n"
        "- Seat: **Nebtestseat**, house **realshapehouse** — not yet seated.\n\n"
        "<!-- osiris:compiled:begin v=fca376fa250e -->\n"
        "# nebtestseat — seat office\n\n"
        "This is your OFFICE, not a code repo.\n\n"
        "## Who you are\n"
        "- Seat: **nebtestseat**, house **realshapehouse** — durable identity "
        f"`{seat_id}`.\n\n"
        "## Your charter\n"
        "Your charter was never formally declared.\n"
        "<!-- osiris:compiled:end -->\n")
    (office / "CLAUDE.md").write_text(live_shape)

    out = await reissue_office(actions, seat_id=seat_id, because="self-heal, real shape",
                               actor="agent:test", adopt=True)

    assert out["changed"] is True
    after = (office / "CLAUDE.md").read_text()
    assert after.lower().count("# nebtestseat - seat office") == 1
    assert after.count("<!-- osiris:compiled:begin") == 1
    assert after.count("<!-- osiris:compiled:end") == 1


# ═══════════ sweep_stacked_office_headers ═══════════


async def test_stacked_header_sweep_heals_a_stacked_office_through_the_door(
    actions: Actions, tmp_path: Path,
) -> None:
    """The mechanical sub-sweep finds the SAME shape reissue_office(adopt=True) already
    self-heals by hand, heals it through that exact
    code path, and reports the seat in `healed`, never a second copy of the healing logic."""
    worker = await ensure_seat(actions, house="stackedhouse", handle="stackedseat",
                               source="test")
    seat_id = worker["seat_id"]
    worker_obj = await actions.create_or_find_object("Seat", seat_id, "test")
    office = tmp_path / "stacked" / "stackedseat"
    office.mkdir(parents=True)
    await actions.assert_property(worker_obj, "anchor_cwd", str(office), "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    stacked_shape = (
        "# Stackedseat — seat office\n\n"
        "This is your OFFICE, not a code repo.\n\n"
        "<!-- osiris:compiled:begin v=fca376fa250e -->\n"
        "# stackedseat — seat office\n\n"
        "This is your OFFICE, not a code repo.\n\n"
        "## Your charter\n"
        "Your charter was never formally declared.\n"
        "<!-- osiris:compiled:end -->\n")
    (office / "CLAUDE.md").write_text(stacked_shape)

    out = await sweep_stacked_office_headers(actions, actor="agent:test")

    healed_handles = {h["seat"] for h in out["healed"]}
    assert "stackedseat" in healed_handles
    after = (office / "CLAUDE.md").read_text()
    assert after.lower().count("# stackedseat - seat office") == 1


async def test_stacked_header_sweep_leaves_a_clean_office_untouched(
    actions: Actions, tmp_path: Path,
) -> None:
    """A seat whose office was compiled cleanly (no leading duplicate header) is counted
    `clean`, not `healed`. The sweep must never touch what isn't broken."""
    worker = await ensure_seat(actions, house="cleanhouse", handle="cleanseat",
                               source="test")
    seat_id = worker["seat_id"]
    worker_obj = await actions.create_or_find_object("Seat", seat_id, "test")
    office = tmp_path / "clean" / "cleanseat"
    office.mkdir(parents=True)
    await actions.assert_property(worker_obj, "anchor_cwd", str(office), "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    clean_shape = (
        "<!-- osiris:compiled:begin v=fca376fa250e -->\n"
        "# cleanseat — seat office\n\n"
        "This is your OFFICE, not a code repo.\n\n"
        "## Your charter\n"
        "Your charter was never formally declared.\n"
        "<!-- osiris:compiled:end -->\n")
    (office / "CLAUDE.md").write_text(clean_shape)
    before = (office / "CLAUDE.md").read_text()

    out = await sweep_stacked_office_headers(actions, actor="agent:test")

    healed_handles = {h["seat"] for h in out["healed"]}
    assert "cleanseat" not in healed_handles
    assert out["clean"] >= 1
    assert (office / "CLAUDE.md").read_text() == before


async def test_reissue_adopt_still_appends_when_no_office_shaped_header_exists(
    actions: Actions, tmp_path: Path,
) -> None:
    """Genuinely foreign hand-written content (no line shaped like this compiler's own
    header, at all) must still be preserved and appended below. Nothing here resembles
    a managed section, so nothing is safe to replace. Same behavior the pre-existing
    `test_reissue_adopt_appends_a_managed_section_to_a_legacy_office` already proves;
    this specimen just names the boundary explicitly against the new header check."""
    worker = await ensure_seat(actions, house="foreignofficehouse", handle="ForeignSeat",
                               source="test")
    seat_id = worker["seat_id"]
    worker_obj = await actions.create_or_find_object("Seat", seat_id, "test")
    office = tmp_path / "foreignoffice" / "foreignseat"
    office.mkdir(parents=True)
    await actions.assert_property(worker_obj, "anchor_cwd", str(office), "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    foreign_text = "Some completely unrelated hand-written prose, no header at all.\n"
    (office / "CLAUDE.md").write_text(foreign_text)

    out = await reissue_office(actions, seat_id=seat_id, because="adopt foreign",
                               actor="agent:test", adopt=True)

    assert out["changed"] is True
    after = (office / "CLAUDE.md").read_text()
    assert after.startswith(foreign_text)
    assert "<!-- osiris:compiled:begin v=" in after


async def test_reissue_requires_because_and_refuses_an_unknown_seat(
    actions: Actions,
) -> None:
    blank = await reissue_office(actions, seat_id="seat:doesnotexist", because="",
                                 actor="agent:test")
    assert "error" in blank and "because is required" in blank["error"]

    unknown = await reissue_office(actions, seat_id="seat:doesnotexist",
                                   because="a reason", actor="agent:test")
    assert "error" in unknown and "no such seat" in unknown["error"]


# ═══════════ THE ROLLOUT CHECK: names, never counts ═══════════

async def test_boot_rollout_gaps_names_each_of_the_five_reasons_distinctly(
    actions: Actions, tmp_path: Path,
) -> None:
    """The check's whole point: a seat missing its section for FIVE different reasons must
    never collapse into one count, because only `never_compiled` is what adopt=True fixes.
    The others each need a completely different act (a hand fix, establish_office, a plain
    reissue_office, or a separately tracked anchor_cwd bug)."""
    # compiled: not a gap. BOTH CLAUDE.md and its AGENTS.md mirror already exist.
    compiled = await ensure_seat(actions, house="rollouthouse", handle="RolloutCompiled",
                                 anchor_cwd=str(tmp_path / "compiled"), source="test")
    (tmp_path / "compiled").mkdir()
    (tmp_path / "compiled" / "CLAUDE.md").write_text(
        "# hand prose\n\n" + wrap_managed("compiled body", "v1"))
    (tmp_path / "compiled" / "AGENTS.md").write_text(wrap_managed("compiled body", "v1"))

    # never_compiled: has an office and a CLAUDE.md, zero markers.
    never = await ensure_seat(actions, house="rollouthouse", handle="RolloutNever",
                              anchor_cwd=str(tmp_path / "never"), source="test")
    (tmp_path / "never").mkdir()
    (tmp_path / "never" / "CLAUDE.md").write_text("# hand-written orders, pre-compiler\n")

    # malformed: markers present but damaged (a duplicated BEGIN).
    malformed = await ensure_seat(actions, house="rollouthouse", handle="RolloutMalformed",
                                  anchor_cwd=str(tmp_path / "malformed"), source="test")
    (tmp_path / "malformed").mkdir()
    (tmp_path / "malformed" / "CLAUDE.md").write_text(
        wrap_managed("body", "v1") + "\n<!-- osiris:compiled:begin v=rogue -->\n")

    # no_claude_md: has a handle and an anchor_cwd, but no file there yet.
    no_file = await ensure_seat(actions, house="rollouthouse", handle="RolloutNoFile",
                                anchor_cwd=str(tmp_path / "nofile"), source="test")

    # no_office: no anchor_cwd on record at all.
    no_office = await ensure_seat(actions, house="rollouthouse", handle="RolloutNoOffice",
                                  source="test")

    # no_agents_md: CLAUDE.md is fine (compiled, well-formed). AGENTS.md was simply never
    # written, the pre-vendor-neutral-mirror population.
    no_agents = await ensure_seat(actions, house="rollouthouse", handle="RolloutNoAgents",
                                  anchor_cwd=str(tmp_path / "noagents"), source="test")
    (tmp_path / "noagents").mkdir()
    (tmp_path / "noagents" / "CLAUDE.md").write_text(wrap_managed("body", "v1"))

    gaps = await boot_rollout_gaps(actions.pool)
    by_seat = {g["seat_id"]: g for g in gaps}

    assert compiled["seat_id"] not in by_seat
    assert by_seat[never["seat_id"]]["reason"] == "never_compiled"
    assert by_seat[malformed["seat_id"]]["reason"] == "malformed"
    assert by_seat[no_file["seat_id"]]["reason"] == "no_claude_md"
    assert by_seat[no_office["seat_id"]]["reason"] == "no_office"
    assert by_seat[no_agents["seat_id"]]["reason"] == "no_agents_md"


async def test_boot_rollout_gaps_silent_when_every_active_seat_is_compiled(
    actions: Actions, tmp_path: Path,
) -> None:
    seat = await ensure_seat(actions, house="cleanhouse", handle="AllCompiled",
                             anchor_cwd=str(tmp_path / "clean"), source="test")
    (tmp_path / "clean").mkdir()
    (tmp_path / "clean" / "CLAUDE.md").write_text(wrap_managed("body", "v1"))
    (tmp_path / "clean" / "AGENTS.md").write_text(wrap_managed("body", "v1"))
    gaps = await boot_rollout_gaps(actions.pool)
    assert seat["seat_id"] not in {g["seat_id"] for g in gaps}


def test_boot_rollout_gap_notes_names_the_seat_the_house_and_the_fix() -> None:
    notes = boot_rollout_gap_notes([
        {"seat_id": "seat:aaa", "handle": "Anders", "house": "anders", "reason": "never_compiled"},
        {"seat_id": "seat:bbb", "handle": "Bort", "house": "", "reason": "no_office"},
    ])
    assert len(notes) == 2
    assert "Anders (anders)" in notes[0]
    assert reissue_call("seat:aaa", adopt=True) in notes[0]
    assert "Bort (no house)" in notes[1] and "not an adopt target" in notes[1]


def test_boot_rollout_gap_notes_no_agents_md_gets_its_own_wording() -> None:
    """Distinct from every other reason's phrasing. CLAUDE.md's own section is fine here,
    so the note must never claim the seat 'has no compiled section' (false), and the fix
    is a plain reissue, not an adopt=True (no marker damage to self-heal)."""
    notes = boot_rollout_gap_notes([
        {"seat_id": "seat:ccc", "handle": "Cato", "house": "catohouse",
         "reason": "no_agents_md"},
    ])
    assert len(notes) == 1
    assert "Cato (catohouse)" in notes[0]
    assert "no AGENTS.md" in notes[0]
    assert "has no compiled section" not in notes[0]
    assert reissue_call("seat:ccc") in notes[0] and "adopt=True" not in notes[0]


def test_boot_rollout_gap_notes_silent_on_an_empty_list() -> None:
    assert boot_rollout_gap_notes([]) == []


_SEAT_CALL_RE = re.compile(r"seat\(action='(\w+)'((?:, \w+=(?:'[^']*'|\w+))*)\)")


def _assert_names_a_real_seat_call(text: str, *, adopt: bool) -> None:
    """The advice names an action the `seat` verb really dispatches, passes only parameters
    that action accepts, supplies every one it requires, and carries `adopt` only when the
    advice is for a first compile. Read from the verb's own parameter table, so a rename
    there fails here instead of leaving a seat told to call something that is refused."""
    from src.mcp_server import _SEAT_ACTION_PARAMS

    calls = _SEAT_CALL_RE.findall(text)
    assert len(calls) == 1, text
    action, arg_text = calls[0]
    assert action in _SEAT_ACTION_PARAMS, f"{action!r} is not a real seat action"
    given = re.findall(r"(\w+)=", arg_text)
    accepted, required = _SEAT_ACTION_PARAMS[action]
    assert set(given) <= set(accepted)
    assert set(required) <= set(given)
    assert ("adopt" in given) is adopt


def test_every_reissue_advice_names_a_real_seat_action() -> None:
    plain = reissue_call("seat:abc")
    first_compile = reissue_call("seat:abc", adopt=True)
    _assert_names_a_real_seat_call(plain, adopt=False)
    _assert_names_a_real_seat_call(first_compile, adopt=True)
    assert "target='seat:abc'" in plain

    notes = boot_rollout_gap_notes([
        {"seat_id": "seat:aaa", "handle": "Anders", "house": "anders",
         "reason": "never_compiled"},
        {"seat_id": "seat:ccc", "handle": "Cato", "house": "catohouse",
         "reason": "no_agents_md"},
    ])
    never_compiled, no_agents_md = notes
    _assert_names_a_real_seat_call(never_compiled, adopt=True)
    _assert_names_a_real_seat_call(no_agents_md, adopt=False)
    assert "reissue_office" not in "".join(notes)

    _assert_names_a_real_seat_call(establish_call("seat:abc"), adopt=False)
    (no_claude_md,) = boot_rollout_gap_notes([
        {"seat_id": "seat:ddd", "handle": "Dido", "house": "dido", "reason": "no_claude_md"},
    ])
    _assert_names_a_real_seat_call(no_claude_md, adopt=False)
    assert "target='seat:ddd'" in no_claude_md
    assert "establish_office" not in no_claude_md and "mint_seat" not in no_claude_md


async def test_reissue_refusal_for_a_missing_claude_md_names_a_real_call(
    actions: Actions, tmp_path: Path,
) -> None:
    seat = await ensure_seat(actions, house="bare", handle="Bare",
                             anchor_cwd=str(tmp_path / "bare"), source="test")
    (tmp_path / "bare").mkdir()
    out = await reissue_office(actions, seat_id=seat["seat_id"], because="test",
                               actor="agent:test")
    assert "error" in out
    _assert_names_a_real_seat_call(out["error"], adopt=False)
    assert "establish_office" not in out["error"]


# ═══ THE DRIFT CHECK ══════════════════════════


async def test_boot_drift_gaps_flags_a_seat_stamped_with_an_older_version(
    actions: Actions, tmp_path: Path,
) -> None:
    seat = await ensure_seat(actions, house="drifthouse", handle="Drifted",
                             anchor_cwd=str(tmp_path / "drifted"), source="test")
    obj = await actions.create_or_find_object("Seat", seat["seat_id"], "test")
    await actions.assert_property(obj, "boot_compiled_version", "stale-hash-000000",
                                  "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")
    gaps = await boot_drift_gaps(actions.pool)
    mine = [g for g in gaps if g["seat_id"] == seat["seat_id"]]
    assert len(mine) == 1
    assert mine[0]["stamped_version"] == "stale-hash-000000"
    assert mine[0]["current_version"] == template_version()


async def test_boot_drift_gaps_silent_when_stamped_matches_current(
    actions: Actions, tmp_path: Path,
) -> None:
    seat = await ensure_seat(actions, house="drifthouse", handle="Current",
                             anchor_cwd=str(tmp_path / "current"), source="test")
    obj = await actions.create_or_find_object("Seat", seat["seat_id"], "test")
    await actions.assert_property(obj, "boot_compiled_version", template_version(),
                                  "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")
    gaps = await boot_drift_gaps(actions.pool)
    assert seat["seat_id"] not in {g["seat_id"] for g in gaps}


async def test_boot_drift_gaps_silent_when_no_testimony_at_all(
    actions: Actions, tmp_path: Path,
) -> None:
    """No `boot_compiled_version` yet (never reissued since this property started being
    written, or still mid-rollout) is boot_rollout_gaps' own population, NOT a drift
    gap, kept distinct rather than double-counted under a fix that wouldn't address it."""
    seat = await ensure_seat(actions, house="drifthouse", handle="NeverReissued",
                             anchor_cwd=str(tmp_path / "never_reissued"), source="test")
    gaps = await boot_drift_gaps(actions.pool)
    assert seat["seat_id"] not in {g["seat_id"] for g in gaps}


async def test_boot_drift_nudge_sweep_opens_an_obligation_naming_the_fix(
    actions: Actions, tmp_path: Path,
) -> None:
    seat = await ensure_seat(actions, house="drifthouse", handle="Nudgeme",
                             anchor_cwd=str(tmp_path / "nudgeme"), source="test")
    obj = await actions.create_or_find_object("Seat", seat["seat_id"], "test")
    await actions.assert_property(obj, "boot_compiled_version", "stale-hash-111111",
                                  "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")
    out = await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert out["nudged"] == [seat["seat_id"]]
    assert out["errors"] == []
    # canonical is a summary hash, not seat-addressable: find via owner instead
    row = await actions.pool.fetchrow(
        "SELECT ca.object_id FROM current_assertions ca "
        "WHERE ca.name='owner' AND ca.value #>> '{}' = $1", seat["seat_id"])
    assert row is not None
    props = await _props(actions.pool, row["object_id"])
    assert props["kind"] == "obligation"
    assert reissue_call(seat["seat_id"]) in props["summary"]
    assert "adopt" not in props["summary"]  # a drifted seat already has markers: adopt is refused
    _assert_names_a_real_seat_call(props["summary"], adopt=False)
    assert props["arc"] == "Fleet-Hygiene"


async def test_boot_drift_nudge_sweep_is_idempotent_on_repeat_ticks(
    actions: Actions, tmp_path: Path,
) -> None:
    """open_thread's own summary-hash dedup means a second sweep over the SAME
    (stamped, current) pair mints nothing new: the natural no-repeat-nudge behavior,
    no separate 'already nudged' marker needed."""
    seat = await ensure_seat(actions, house="drifthouse", handle="Nudgetwice",
                             anchor_cwd=str(tmp_path / "nudgetwice"), source="test")
    obj = await actions.create_or_find_object("Seat", seat["seat_id"], "test")
    await actions.assert_property(obj, "boot_compiled_version", "stale-hash-222222",
                                  "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")
    before = await actions.pool.fetchval("SELECT count(*) FROM objects WHERE type='Thread'")
    await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    after_first = await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='Thread'")
    await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    after_second = await actions.pool.fetchval(
        "SELECT count(*) FROM objects WHERE type='Thread'")
    assert after_first == before + 1
    assert after_second == after_first


async def test_boot_drift_nudge_sweep_silent_when_nothing_is_stale(
    actions: Actions,
) -> None:
    out = await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert out == {"gaps": 0, "nudged": [], "updated": [], "superseded": [], "closed": [],
                   "errors": []}


# ═══ THE CHARTER RENDERS TRUE AFTER A REISSUE ══════════════════

async def test_reissue_renders_the_real_charter_never_never_formally_declared(
    actions: Actions, tmp_path: Path,
) -> None:
    """A real live specimen: a chartered seat's office text read 'Your charter
    was never formally declared' after a reissue. `compile_managed_body`'s own
    `charter_block` is a live `charter_of()` read at reissue time (never cached). This
    is downstream of set_charter's own atomicity fix: the SAME
    declared-by-display-name-then-re-declared shape that fix's own regression test proves
    (a real charter, wiped by a second declaration under the old code's raw-string diff)
    must still render its real governance after a reissue, not the never-declared
    fallback. A single plain-canonical declaration alone never reproduces the old bug,
    confirmed empirically against the pre-fix code before writing this specimen."""
    from src.orchestrator.charter import set_charter
    from src.parsers.base import EvidenceClass

    proj = await actions.create_or_find_object(
        "SoftwareProject", "repo:reissue-charter-proj", "test")
    await actions.assert_property(proj, "name", "ReissueCharterProjDisplay", "test",
                                  datetime.now(UTC), 0.9,
                                  evidence_class=EvidenceClass.SELF_DECLARED.value)
    await ensure_seat(actions, house="reissuecharterhouse", handle="ReissueCharterBoss",
                      source="test")
    minted = await mint_seat(actions, manager="ReissueCharterBoss",
                             handle="ReissueChartered", office_root=tmp_path / "seats",
                             actor="agent:test")
    seat_id = minted["seat_id"]
    orders_path = tmp_path / "seats" / "reissuechartered" / "CLAUDE.md"

    await set_charter(actions, seat_id, ["ReissueCharterProjDisplay"], actor="agent:test")
    await set_charter(actions, seat_id, ["ReissueCharterProjDisplay"], actor="agent:test")
    out = await reissue_office(actions, seat_id=seat_id,
                               because="charter landed, recompiling", actor="agent:test")
    assert out["changed"] is True
    after = orders_path.read_text()
    assert "never formally declared" not in after
    # the office line now shows the project's live NAME with its canonical
    # beside it, resolved at render time, never the bare canonical alone.
    assert "You govern: `ReissueCharterProjDisplay (repo:reissue-charter-proj)`." in after


async def test_reissue_office_govern_line_shows_the_name_beside_the_canonical_deckards_shape(
    actions: Actions, tmp_path: Path,
) -> None:
    """The presentation half of a real finding: charter_of and
    set_charter are correct to operate in canonical space forever (that's WHY a rename
    can never need to touch a governs edge), but a human reads offices, not canonicals,
    and a real office line was observed to read "You govern: `xxit`" even after a real
    reissue post-rename. Resolved LIVE at render time so a rename shows through without
    any cascade touching the charter itself."""
    from src.orchestrator.charter import set_charter

    proj = await actions.create_or_find_object("SoftwareProject", "repo:xxit", "test")
    await actions.assert_property(proj, "name", "handlingtheloop", "test",
                                  datetime.now(UTC), 0.95, evidence_class="self_declared")
    await ensure_seat(actions, house="deckardhouse", handle="DeckardBoss", source="test")
    minted = await mint_seat(actions, manager="DeckardBoss", handle="DeckardOffice",
                             office_root=tmp_path / "seats", actor="agent:test")
    seat_id = minted["seat_id"]
    orders_path = tmp_path / "seats" / "deckardoffice" / "CLAUDE.md"

    await set_charter(actions, seat_id, ["xxit"], actor="agent:test")
    out = await reissue_office(actions, seat_id=seat_id,
                               because="test: real observed office line shape", actor="agent:test")
    assert out["changed"] is True
    after = orders_path.read_text()
    assert "You govern: `handlingtheloop (repo:xxit)`." in after
    assert "You govern: `xxit`." not in after


# ═══════════ migrate_identity_to_charter (task #141) ═══════════


async def _mint_tree_bound(
    actions: Actions, tmp_path: Path, *, handle: str, boss_handle: str,
) -> tuple[str, Path, Path]:
    """Mint a worker seat, bind its tree to a directory distinct from its office, and
    return (seat_id, orders_path, charter_path)."""
    await ensure_seat(actions, house=f"{handle.lower()}house", handle=boss_handle,
                      source="test")
    minted = await mint_seat(actions, manager=boss_handle, handle=handle,
                             office_root=tmp_path / "seats", actor="agent:test")
    seat_id = minted["seat_id"]
    office = tmp_path / "seats" / handle.lower()
    orders_path = office / "CLAUDE.md"
    charter_path = office / "charter.md"
    tree = tmp_path / "trees" / handle.lower()
    tree.mkdir(parents=True)
    await bind_seat_tree(actions, seat_id=seat_id, tree_cwd=str(tree), actor="operator",
                         because="test: code checkout distinct from office")
    return seat_id, orders_path, charter_path


async def test_migrate_identity_moves_real_hand_written_content(
    actions: Actions, tmp_path: Path,
) -> None:
    seat_id, orders_path, charter_path = await _mint_tree_bound(
        actions, tmp_path, handle="MigrateWorker", boss_handle="MigrateBoss")
    narrative = ("# MigrateWorker: WHY YOU EXIST\nThis seat was minted for a very "
                "specific reason, hand-written long ago.\n\n")
    orders_path.write_text(narrative + orders_path.read_text())
    charter_before = charter_path.read_text()
    assert charter_before  # scaffolded by mint_seat's own _CHARTER_TEMPLATE

    out = await migrate_identity_to_charter(
        actions, seat_id=seat_id, because="task #141 migration", actor="agent:test")
    assert out["migrated"] is True
    assert out["dry_run"] is False

    charter_after = charter_path.read_text()
    assert charter_after.startswith("<!-- osiris:identity-migrated:v1 -->")
    assert "## Identity (migrated from CLAUDE.md)" in charter_after
    assert "WHY YOU EXIST" in charter_after
    assert "specific reason, hand-written long ago." in charter_after
    # (f) charter.md's own pre-existing content survives byte-for-byte below the new block
    assert charter_after.endswith(charter_before)

    orders_after = orders_path.read_text()
    assert "WHY YOU EXIST" not in orders_after
    assert "identity content has moved to charter.md" in orders_after
    assert "<!-- osiris:compiled:begin v=" in orders_after
    assert "<!-- osiris:compiled:end -->" in orders_after


async def test_migrate_identity_is_idempotent_on_a_second_call(
    actions: Actions, tmp_path: Path,
) -> None:
    seat_id, orders_path, charter_path = await _mint_tree_bound(
        actions, tmp_path, handle="TwiceWorker", boss_handle="TwiceBoss")
    orders_path.write_text("# hand-written identity\nSome real prose.\n\n"
                           + orders_path.read_text())

    first = await migrate_identity_to_charter(
        actions, seat_id=seat_id, because="first migration", actor="agent:test")
    assert first["migrated"] is True
    charter_once = charter_path.read_text()
    orders_once = orders_path.read_text()

    second = await migrate_identity_to_charter(
        actions, seat_id=seat_id, because="second migration attempt", actor="agent:test")
    assert second["migrated"] is False
    assert "already migrated" in second["reason"]
    assert charter_path.read_text() == charter_once  # unchanged, byte for byte
    assert orders_path.read_text() == orders_once


async def test_migrate_identity_leaves_a_non_tree_bound_seat_untouched(
    actions: Actions, tmp_path: Path,
) -> None:
    await ensure_seat(actions, house="notreehouse", handle="NoTreeBoss", source="test")
    minted = await mint_seat(actions, manager="NoTreeBoss", handle="NoTreeWorker",
                             office_root=tmp_path / "seats", actor="agent:test")
    seat_id = minted["seat_id"]
    orders_path = tmp_path / "seats" / "notreeworker" / "CLAUDE.md"
    charter_path = tmp_path / "seats" / "notreeworker" / "charter.md"
    orders_path.write_text("# hand-written identity\nSome real prose.\n\n"
                           + orders_path.read_text())
    orders_before = orders_path.read_text()
    charter_before = charter_path.read_text()

    out = await migrate_identity_to_charter(
        actions, seat_id=seat_id, because="attempted migration", actor="agent:test")
    assert out["migrated"] is False
    assert "not tree-bound" in out["reason"]
    assert orders_path.read_text() == orders_before
    assert charter_path.read_text() == charter_before


async def test_migrate_identity_dry_run_computes_preview_and_touches_no_files(
    actions: Actions, tmp_path: Path,
) -> None:
    seat_id, orders_path, charter_path = await _mint_tree_bound(
        actions, tmp_path, handle="DryRunWorker", boss_handle="DryRunBoss")
    orders_path.write_text("# hand-written identity\nSome real prose.\n\n"
                           + orders_path.read_text())
    orders_before = orders_path.read_text()
    charter_before = charter_path.read_text()

    out = await migrate_identity_to_charter(
        actions, seat_id=seat_id, because="dry run preview", actor="agent:test",
        dry_run=True)
    assert out["migrated"] is True
    assert out["dry_run"] is True
    assert "Some real prose." in out["prepended_to_charter"]
    assert "<!-- osiris:identity-migrated:v1 -->" in out["prepended_to_charter"]
    assert "identity content has moved to charter.md" in out["claude_md_pointer"]
    # nothing written to disk
    assert orders_path.read_text() == orders_before
    assert charter_path.read_text() == charter_before

    # a real (non-dry-run) call afterward still succeeds and actually migrates
    real = await migrate_identity_to_charter(
        actions, seat_id=seat_id, because="real migration after dry run",
        actor="agent:test")
    assert real["migrated"] is True
    assert real["dry_run"] is False
    assert orders_path.read_text() != orders_before


async def test_migrate_identity_whitespace_only_hand_written_span_is_a_no_op(
    actions: Actions, tmp_path: Path,
) -> None:
    """A freshly-minted, tree-bound office has NOTHING hand-written above the compiled
    markers yet (mint_seat writes the wrapped section alone): the exact 'nothing worth
    migrating' case."""
    seat_id, orders_path, charter_path = await _mint_tree_bound(
        actions, tmp_path, handle="EmptySpanWorker", boss_handle="EmptySpanBoss")
    orders_before = orders_path.read_text()
    charter_before = charter_path.read_text()
    assert orders_before.startswith("<!-- osiris:compiled:begin v=")

    out = await migrate_identity_to_charter(
        actions, seat_id=seat_id, because="attempted migration", actor="agent:test")
    assert out["migrated"] is False
    assert "nothing worth migrating" in out["reason"]
    assert orders_path.read_text() == orders_before
    assert charter_path.read_text() == charter_before


async def test_reissue_office_wires_the_migration_automatically(
    actions: Actions, tmp_path: Path,
) -> None:
    """`seat(action='reissue_office')` on a tree-bound seat performs the migration as
    part of the SAME call, no separate migrate step required."""
    seat_id, orders_path, charter_path = await _mint_tree_bound(
        actions, tmp_path, handle="WiredWorker", boss_handle="WiredBoss")
    orders_path.write_text("# hand-written identity\nWired-in prose.\n\n"
                           + orders_path.read_text())

    out = await reissue_office(actions, seat_id=seat_id, because="reissue with migration",
                               actor="agent:test")
    assert out["identity_migration"]["migrated"] is True
    assert "Wired-in prose." in charter_path.read_text()
    assert "Wired-in prose." not in orders_path.read_text()
    assert "<!-- osiris:compiled:begin v=" in orders_path.read_text()

    # a second reissue is a true no-op on the migration side
    again = await reissue_office(actions, seat_id=seat_id, because="second reissue",
                                 actor="agent:test")
    assert again["identity_migration"]["migrated"] is False


# ═══ ONE OPEN NUDGE PER SEAT AND CONDITION ═══════════════════════════════════════


async def _stamp(actions: Actions, seat_id: str, version: str) -> None:
    obj = await actions.create_or_find_object("Seat", seat_id, "test")
    await actions.assert_property(obj, "boot_compiled_version", version, "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")


async def _drifted(actions: Actions, tmp_path: Path, handle: str,
                   stamped: str = "stale-hash-000000") -> dict[str, str]:
    seat = await ensure_seat(actions, house="drifthouse", handle=handle,
                             anchor_cwd=str(tmp_path / handle.lower()), source="test")
    await _stamp(actions, seat["seat_id"], stamped)
    gaps = await boot_drift_gaps(actions.pool)
    (gap,) = [g for g in gaps if g["seat_id"] == seat["seat_id"]]
    return gap


async def _seed(actions: Actions, seat_id: str, summary: str) -> None:
    from src.orchestrator.capture import open_thread

    await open_thread(actions, summary, kind="obligation", owner=seat_id,
                      arc="Fleet-Hygiene", source="cron:test")


def _em_dash_wording(gap: dict[str, str]) -> str:
    return (f"{gap['handle']}'s boot orders are stale \u2014 compiled against template "
            f"v{gap['stamped_version']}, current is v{gap['current_version']}. "
            "reissue_office(adopt=True) would refresh the managed section.")


def _colon_wording(gap: dict[str, str]) -> str:
    return (f"{gap['handle']}'s boot orders are stale: compiled against template "
            f"v{gap['stamped_version']}, current is v{gap['current_version']}. "
            "reissue_office(adopt=True) would refresh the managed section.")


async def _thread_count(actions: Actions) -> int:
    return int(await actions.pool.fetchval("SELECT count(*) FROM objects WHERE type='Thread'"))


async def test_every_wording_generation_collapses_to_one_open_nudge(
    actions: Actions, tmp_path: Path,
) -> None:
    """The measured defect: one drifted seat held an open nudge per wording generation,
    because a thread's canonical hashes its summary. The sweep keeps the thread already
    carrying the current wording and resolves the rest as superseded."""
    gap = await _drifted(actions, tmp_path, "Gens")
    seat_id = gap["seat_id"]
    await _seed(actions, seat_id, _em_dash_wording(gap))
    await _seed(actions, seat_id, _colon_wording(gap))
    await _seed(actions, seat_id, drift_nudge_summary(gap))
    assert len((await _open_drift_nudges(actions.pool))[seat_id]) == 3

    out = await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert out["errors"] == []
    assert out["nudged"] == [] and out["updated"] == []
    assert len(out["superseded"]) == 2

    (only,) = (await _open_drift_nudges(actions.pool))[seat_id]
    assert only["effective"] == drift_nudge_summary(gap)


async def test_an_old_wording_is_corrected_in_place_not_duplicated(
    actions: Actions, tmp_path: Path,
) -> None:
    gap = await _drifted(actions, tmp_path, "Reword")
    seat_id = gap["seat_id"]
    await _seed(actions, seat_id, _em_dash_wording(gap))
    await _seed(actions, seat_id, _colon_wording(gap))
    before = await _thread_count(actions)

    out = await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert out["updated"] == [seat_id] and out["nudged"] == []
    assert len(out["superseded"]) == 1
    assert await _thread_count(actions) == before  # corrected, never a new sibling

    (only,) = (await _open_drift_nudges(actions.pool))[seat_id]
    assert only["effective"] == drift_nudge_summary(gap)
    assert "adopt" not in only["effective"]


async def test_a_repeat_tick_over_an_unchanged_board_writes_nothing(
    actions: Actions, tmp_path: Path,
) -> None:
    gap = await _drifted(actions, tmp_path, "Steady")
    await _seed(actions, gap["seat_id"], _em_dash_wording(gap))
    await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    before = await _thread_count(actions)

    again = await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert (again["nudged"], again["updated"], again["superseded"], again["closed"]) == (
        [], [], [], [])
    assert await _thread_count(actions) == before


async def test_a_new_template_version_updates_the_same_thread(
    actions: Actions, tmp_path: Path,
) -> None:
    gap = await _drifted(actions, tmp_path, "Bumped", stamped="stamp-aaaa")
    seat_id = gap["seat_id"]
    first = await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert first["nudged"] == [seat_id]
    before = await _thread_count(actions)

    await _stamp(actions, seat_id, "stamp-bbbb")
    second = await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert second["updated"] == [seat_id] and second["nudged"] == []
    assert await _thread_count(actions) == before
    (only,) = (await _open_drift_nudges(actions.pool))[seat_id]
    assert "vstamp-bbbb" in only["effective"]


async def test_a_seat_no_longer_drifted_has_its_nudges_closed(
    actions: Actions, tmp_path: Path,
) -> None:
    """A seat that reissued: stamped now equals current, so every open nudge it carries,
    of any wording, resolves. A seat still drifted keeps its own."""
    done = await _drifted(actions, tmp_path, "Reissued")
    still = await _drifted(actions, tmp_path, "Stillstale")
    await _seed(actions, done["seat_id"], _em_dash_wording(done))
    await _seed(actions, done["seat_id"], _colon_wording(done))
    await _seed(actions, still["seat_id"], _colon_wording(still))
    await _stamp(actions, done["seat_id"], template_version())  # the reissue

    out = await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert len(out["closed"]) == 2
    open_now = await _open_drift_nudges(actions.pool)
    assert done["seat_id"] not in open_now
    assert len(open_now[still["seat_id"]]) == 1


async def test_the_sweep_never_touches_a_thread_that_is_not_its_own(
    actions: Actions, tmp_path: Path,
) -> None:
    """Ownership boundary: only threads minted in the nudge's own shape are read or
    written. The same owner's other obligations, even one quoting the phrase, stay open."""
    from src.orchestrator.capture import open_thread

    done = await _drifted(actions, tmp_path, "Bystander")
    await _stamp(actions, done["seat_id"], template_version())
    unrelated = await open_thread(
        actions, "finish the migration review", kind="obligation",
        owner=done["seat_id"], source="agent:test")
    quoting = await open_thread(
        actions, "note to self: the boot orders are stale in my own view, discuss",
        kind="obligation", owner=done["seat_id"], source="agent:test")

    out = await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert out["closed"] == []
    for tid in (unrelated, quoting):
        status = await actions.pool.fetchval(
            "SELECT a.value #>> '{}' FROM current_assertions a WHERE a.object_id=$1 "
            "AND a.name='status' ORDER BY a.confidence DESC, a.observed_at DESC LIMIT 1", tid)
        assert status == "open"


# ═══ THE STALE-OFFICE REISSUE ═════════════════════════════════════════════════════


async def _stale_office(actions: Actions, tmp_path: Path, house: str, handle: str,
                        boss: str) -> tuple[str, Path, str]:
    """A minted office whose managed span reads as an older template: one line altered
    inside the markers, the begin marker's version and the seat's stamp both old. Hand
    text is appended after the markers. Returns (seat_id, CLAUDE.md path, hand text)."""
    await ensure_seat(actions, house=house, handle=boss, source="test")
    minted = await mint_seat(actions, manager=boss, handle=handle,
                             office_root=tmp_path / "seats", actor="agent:test")
    seat_id = minted["seat_id"]
    path = tmp_path / "seats" / handle.lower() / "CLAUDE.md"
    text = path.read_text()
    text = text.replace(f"v={template_version()}", "v=oldstamp0000", 1)
    text = text.replace("## Ending a turn", "## Ending a turn (old wording)", 1) \
        if "## Ending a turn" in text else text
    hand = "\n## MY OWN NOTES\nkeep this exactly\n"
    path.write_text(text + hand)
    await _stamp(actions, seat_id, "oldstamp0000")
    return seat_id, path, hand


async def test_reissue_stale_offices_dry_run_reports_and_writes_nothing(
    actions: Actions, tmp_path: Path,
) -> None:
    from src.orchestrator.boot_compiler import reissue_stale_offices

    seat_id, path, _ = await _stale_office(actions, tmp_path, "staleh1", "StaleOne", "StaleBoss1")
    before = path.read_text()
    out = await reissue_stale_offices(actions, actor="agent:test",
                                      houses=frozenset({"staleh1"}), dry_run=True)
    assert path.read_text() == before
    (row,) = [r for r in out["would_change"] if r["seat"] == "StaleOne"]
    assert "(template stamp)" in row["sections"]
    assert row["from"] == "oldstamp0000" and row["to"] == template_version()
    assert out["updated"] == []
    assert [g for g in await boot_drift_gaps(actions.pool) if g["seat_id"] == seat_id]


async def test_reissue_stale_offices_touches_only_the_managed_span_and_closes_the_nudge(
    actions: Actions, tmp_path: Path,
) -> None:
    from src.orchestrator.boot_compiler import reissue_stale_offices

    seat_id, path, hand = await _stale_office(
        actions, tmp_path, "staleh2", "StaleTwo", "StaleBoss2")
    await apply_boot_drift_nudge_sweep(actions, actor="agent:test")
    assert (await _open_drift_nudges(actions.pool)).get(seat_id)
    out = await reissue_stale_offices(actions, actor="agent:test",
                                      houses=frozenset({"staleh2"}), dry_run=False)
    assert [u["seat"] for u in out["updated"]] == ["StaleTwo"]
    after = path.read_text()
    assert after.endswith(hand)  # the seat's own text, byte for byte
    assert f"v={template_version()}" in after and "oldstamp0000" not in after
    assert not [g for g in await boot_drift_gaps(actions.pool) if g["seat_id"] == seat_id]
    assert not (await _open_drift_nudges(actions.pool)).get(seat_id)  # resolved itself
    again = await reissue_stale_offices(actions, actor="agent:test",
                                        houses=frozenset({"staleh2"}), dry_run=False)
    assert again["updated"] == [] and again["stale"] == 0  # idempotent


async def test_reissue_stale_offices_skips_other_houses_and_refuses_damaged_markers(
    actions: Actions, tmp_path: Path,
) -> None:
    from src.orchestrator.boot_compiler import reissue_houses, reissue_stale_offices

    _, other_path, _ = await _stale_office(actions, tmp_path, "staleh3", "StaleThree", "StaleBoss3")
    _, bad_path, _ = await _stale_office(actions, tmp_path, "staleh4", "StaleFour", "StaleBoss4")
    bad_path.write_text(bad_path.read_text() + "\n<!-- osiris:compiled:end -->\n")
    other_before = other_path.read_text()
    out = await reissue_stale_offices(actions, actor="agent:test",
                                      houses=frozenset({"staleh4"}), dry_run=False)
    assert other_path.read_text() == other_before  # outside the scope: untouched
    assert [r["seat"] for r in out["refused"]] == ["StaleFour"]
    assert out["updated"] == []
    assert reissue_houses("*") is None
    assert reissue_houses("") == frozenset()
    assert reissue_houses("osiris, alfred") == frozenset({"osiris", "alfred"})


async def test_reissue_stamp_follows_a_file_that_already_matches(
    actions: Actions, tmp_path: Path,
) -> None:
    """A section already on the live template but carrying an older stamp would read as
    drifted forever; the reissue refreshes the stamp even when the text is unchanged."""
    await ensure_seat(actions, house="staleh5", handle="StaleBoss5", source="test")
    minted = await mint_seat(actions, manager="StaleBoss5", handle="StaleFive",
                             office_root=tmp_path / "seats", actor="agent:test")
    await reissue_office(actions, seat_id=minted["seat_id"], because="settle the text",
                         actor="agent:test", migrate_identity=False)
    await _stamp(actions, minted["seat_id"], "oldstamp0000")
    pth = tmp_path / "seats" / "stalefive" / "CLAUDE.md"
    snap = pth.read_text()
    out = await reissue_office(actions, seat_id=minted["seat_id"], because="stamp check",
                               actor="agent:test", migrate_identity=False)
    assert pth.read_text() == snap  # and no blank line piles up per reissue
    assert out["changed"] is False
    assert not [g for g in await boot_drift_gaps(actions.pool)
                if g["seat_id"] == minted["seat_id"]]
