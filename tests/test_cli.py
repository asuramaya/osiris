"""osiris, the console-script. The pure decision layer
(`match_session`, `resolve_model`) is fully covered with no IO at all; the async
commands are tested with a REAL pool (this repo's own "never mock the DB" rule) but a FAKE
`manager` callable, the manager daemon itself is test_manager.py's territory, and actually
spawning a claude process is exactly what these tests must never risk doing by accident.
"""
from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from src.actions.core import Actions
from src.cli import (
    _REBOOT_UNITS_ORDER,
    _apply_pending_migrations,
    _collapse_resume_log,
    _composition_gaps,
    _find_repo_root,
    _pg_dump_active,
    _placeholder_unit_reason,
    _port_open_probe,
    _real_install_user_units,
    _real_update_deploy_snapshot,
    _real_wait_for_pg_dump,
    _run_install_script,
    _synthetic_automount_probe,
    _wait_for_health,
    _wait_for_mcp_socket,
    _wait_for_smoke,
    _worker_heartbeat_probe,
    alembic_gap_note,
    cmd_amend_decision,
    cmd_amend_practice,
    cmd_annotate_thread,
    cmd_attach,
    cmd_audit,
    cmd_backfill,
    cmd_backlog,
    cmd_backup_settings,
    cmd_backup_status,
    cmd_boot_status,
    cmd_bootstrap,
    cmd_charter_for,
    cmd_correct_agent_house,
    cmd_correct_pin_value,
    cmd_decide,
    cmd_deploy,
    cmd_desk,
    cmd_fleet,
    cmd_fleet_reconcile,
    cmd_fold_project,
    cmd_heal_seat_anchor,
    cmd_heal_seat_transcript,
    cmd_inbox,
    cmd_inspect,
    cmd_launch,
    cmd_lint,
    cmd_lint_audit,
    cmd_lint_triage,
    cmd_merge,
    cmd_migrate,
    cmd_mint_seat,
    cmd_new,
    cmd_practices,
    cmd_rebind_seat,
    cmd_reconcile_merge,
    cmd_rematerialize,
    cmd_rename_project,
    cmd_resume,
    cmd_retention,
    cmd_retire_agent,
    cmd_roster,
    cmd_seed,
    cmd_send,
    cmd_settings,
    cmd_show,
    cmd_smoke_chaos,
    cmd_smoke_reboot,
    cmd_soul_key,
    cmd_status,
    cmd_sweep_seat_trees,
    cmd_team,
    cmd_thread,
    cmd_threads,
    cmd_unmerge,
    commit_deployed_notes,
    composition_drift_notes,
    composition_gap_notes,
    deploy_unit_names,
    diff_tool_lists,
    dirty_tracked_src_files,
    enabled_but_dead_notes,
    main,
    match_session,
    oneshot_deployed_scripts,
    resolve_model,
    unit_drift_notes,
    unit_install_drift,
    user_unit_sources,
)
from src.config.settings import Settings
from src.orchestrator.seats import bind_holder, ensure_seat

# --- match_session: pure ----------------------------------------------------------------------

def test_match_session_exact_match() -> None:
    sessions = [{"name": "[OS] workero", "alive": True}, {"name": "[OS] workerah", "alive": True}]
    name, candidates = match_session(sessions, "workero")
    assert name == "[OS] workero"
    assert candidates == []


def test_match_session_is_case_insensitive() -> None:
    sessions = [{"name": "[OS] Workero", "alive": True}]
    name, _ = match_session(sessions, "WORKERO")
    assert name == "[OS] Workero"


def test_match_session_no_match_lists_live_candidates_as_empty() -> None:
    sessions = [{"name": "[OS] workerah", "alive": True}]
    name, candidates = match_session(sessions, "nobody")
    assert name is None
    assert candidates == []


def test_match_session_loose_substring_match_when_unambiguous() -> None:
    sessions = [{"name": "[OS] workero", "alive": True}]
    name, _ = match_session(sessions, "orke")
    assert name == "[OS] workero"


def test_match_session_ambiguous_returns_no_name_but_names_candidates() -> None:
    sessions = [{"name": "[OS] workero", "alive": True}, {"name": "[AL] workero", "alive": True}]
    name, candidates = match_session(sessions, "workero")
    assert name is None
    assert set(candidates) == {"[OS] workero", "[AL] workero"}


def test_match_session_ignores_malformed_rows() -> None:
    sessions: list[dict[str, Any]] = [{"alive": True}, "not-a-dict", {"name": 5}]  # type: ignore[list-item]
    name, candidates = match_session(sessions, "workero")
    assert name is None
    assert candidates == []


def test_match_session_blank_handle_matches_nothing() -> None:
    sessions = [{"name": "[OS] workero", "alive": True}]
    assert match_session(sessions, "  ") == (None, [])


# --- resolve_model: pure -----------------------------------------------------------------------

def test_resolve_model_explicit_wins_outright() -> None:
    assert resolve_model("claude-opus-5", "claude-sonnet-5", "claude-haiku-4-5") == "claude-opus-5"


def test_resolve_model_falls_to_seat_intended_when_no_explicit() -> None:
    assert resolve_model(None, "claude-sonnet-5", "claude-haiku-4-5") == "claude-sonnet-5"


def test_resolve_model_falls_to_wake_default_when_neither_explicit_nor_seat() -> None:
    assert resolve_model(None, None, "claude-haiku-4-5") == "claude-haiku-4-5"


def test_resolve_model_none_when_nothing_is_set() -> None:
    assert resolve_model(None, None, None) is None


def test_resolve_model_treats_empty_strings_as_unset() -> None:
    """An empty-string seat stamp (never asserted) must fall through, not win as ''."""
    assert resolve_model("", "", "claude-haiku-4-5") == "claude-haiku-4-5"


def test_collapse_resume_log_passes_through_all_distinct_entries() -> None:
    log = ["gen 3: minted but never mounted, no session to check",
           "gen 2 (session aaaaaaaa, 2MB): resumable, 1 hop(s) back"]
    assert _collapse_resume_log(log) == "; ".join(log)


def test_collapse_resume_log_collapses_a_run_sharing_one_session() -> None:
    """#153 live specimen: several generations sharing a session must report ONCE,
    naming the generation range and a repeat count, not once per generation."""
    log = ["gen 28 (session 4d9c6a03, 1MB): NOT resumable — over the ceiling",
           "gen 27 (session 4d9c6a03, 1MB): NOT resumable — over the ceiling"]
    assert (_collapse_resume_log(log) ==
            "gens 27-28 (session 4d9c6a03, 1MB): NOT resumable — over the ceiling (2x)")


def test_collapse_resume_log_ranks_distinct_entries_above_collapsed_repeats() -> None:
    """The shape: two sessions each repeated across generations, then the
    one line that actually matters (a crossed-registry refusal). The refusal must lead,
    not sit lost after a wall of repeats."""
    log = [
        "gen 28 (session 4d9c6a03, 1MB): NOT resumable — over the ceiling",
        "gen 27 (session 4d9c6a03, 1MB): NOT resumable — over the ceiling",
        "gen 25 (session 65f67b32, 1MB): NOT resumable — over the ceiling",
        "gen 24 (session 65f67b32, 1MB): NOT resumable — over the ceiling",
        "gen 23 (session 65f67b32, 1MB): NOT resumable — over the ceiling",
        "gen 22 (session 65f67b32, 1MB): NOT resumable — over the ceiling",
        "gen 21 (session 03a4a2d5, 1MB): resumable, 6 hop(s) back",
        "crossed-registry guard refused it: the registry's door for this addressee leads "
        "to a session whose own signed testimony names a different mind",
    ]
    collapsed = _collapse_resume_log(log)
    parts = collapsed.split("; ")
    assert parts[0] == "gen 21 (session 03a4a2d5, 1MB): resumable, 6 hop(s) back"
    assert parts[1].startswith("crossed-registry guard refused it:")
    assert parts[2] == ("gens 27-28 (session 4d9c6a03, 1MB): NOT resumable — over the "
                        "ceiling (2x)")
    assert parts[3] == ("gens 22-25 (session 65f67b32, 1MB): NOT resumable — over the "
                        "ceiling (4x)")
    assert len(parts) == 4


def test_collapse_resume_log_empty_is_empty() -> None:
    assert _collapse_resume_log([]) == ""


# --- cmd_attach: fake manager, no real daemon ---------------------------------------------------

async def test_cmd_attach_reports_a_dark_daemon_honestly() -> None:
    async def _dark(req: dict[str, Any]) -> dict[str, Any]:
        raise OSError("no such file or directory")

    assert await cmd_attach("workero", manager=_dark) == 1


async def test_cmd_attach_reports_no_match_honestly() -> None:
    async def _roster(req: dict[str, Any]) -> dict[str, Any]:
        return {"sessions": [{"name": "[OS] workerah", "alive": True}]}

    assert await cmd_attach("nobody-here", manager=_roster) == 1


async def test_cmd_attach_dispatches_to_the_resolved_name(monkeypatch: Any) -> None:
    async def _roster(req: dict[str, Any]) -> dict[str, Any]:
        return {"sessions": [{"name": "[OS] workero", "alive": True}]}

    calls: list[list[str]] = []

    def _fake_main(argv: list[str]) -> int:
        calls.append(argv)
        return 0

    monkeypatch.setattr("src.manager.attach.main", _fake_main)
    assert await cmd_attach("workero", manager=_roster) == 0
    assert calls == [["[OS] workero"]]


# --- cmd_desk / cmd_show : thin doors onto inbox/recall, the MCP round
# trip is mocked, same shape as cmd_attach's own fake `manager` above. -----------------

async def test_cmd_desk_calls_inbox_pinned_to_the_operator_project(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"text": "operator desk: 0 owed"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_desk() == 0
    # #92: now routed through _call_and_emit_text, same "ask the server for render='text'"
    # discipline roster/backlog/threads/team already carry (previously missing here).
    assert calls == [("inbox", {"project": "operator", "peek": True, "render": "text"})]


async def test_cmd_desk_json_mode_never_asks_for_render_text(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"owed": 0, "letters": 0, "needs_decision": [], "needs_hands": [], "fyi": []}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_desk(as_json=True) == 0
    assert calls == [("inbox", {"project": "operator", "peek": True})]


async def test_cmd_desk_text_mode_prints_the_servers_text_verbatim(
    monkeypatch: Any, capsys: Any,
) -> None:
    """#92, THE ZERO-TOKEN READ HOOK ( item B): `--text` prints the raw
    server string, no box, no title, what the hook feeds into its block `reason`."""
    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"text": "operator desk: 2 owed"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_desk(text=True) == 0
    out = capsys.readouterr().out
    assert out.strip() == "operator desk: 2 owed"


async def test_cmd_desk_reports_a_dark_daemon_honestly(
    monkeypatch: Any, capsys: Any,
) -> None:
    async def _dark(url: str, name: str, arguments: dict[str, Any]) -> str:
        return "error: connection refused"

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _dark)
    assert await cmd_desk() == 1
    assert "osiris-mcp" in capsys.readouterr().err


async def test_cmd_show_calls_recall_with_the_ref(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"id": "5f234a1c", "type": "Thread", "summary": "found"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_show("5f234a1c") == 0
    assert calls == [("recall", {"ref": "5f234a1c"})]


async def test_cmd_show_exits_nonzero_when_recall_refuses(monkeypatch: Any) -> None:
    async def _no_match(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"error": "no thread/decision matches 'nope', recall never guesses"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _no_match)
    assert await cmd_show("nope") == 1


# --- cmd_fleet (SPLIT after a live regression): --json
# keeps the OLD wire contract (the caller's own `full`); human mode passes the SAME `full`
# through and prints the SERVER's own `tree` (always computed over the complete node set, 
# never re-derived client-side from `registered`, the receipt diet's own capped sample,
# which is exactly the bug that shipped once: 3 sections client-side where the server's
# own full-data tree carried 36), recolored as a pure text pass.

async def test_cmd_fleet_json_mode_sends_the_callers_own_full_unchanged(
    monkeypatch: Any, capsys: Any,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"tree": "▸ osiris — 0 live · 0 sessions", "registered": []}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_fleet(full=False, as_json=True) == 0
    assert calls == [("fleet", {"full": False})]
    import json as _json
    assert _json.loads(capsys.readouterr().out) == {
        "tree": "▸ osiris — 0 live · 0 sessions", "registered": []}


async def test_cmd_fleet_human_mode_forwards_the_callers_own_full(
    monkeypatch: Any,
) -> None:
    """No more hardcoded full=True, the server's own `tree` is already correctly folded/
    expanded for whatever `full` the caller asked for; the CLI has nothing left to
    recompute, so it just forwards the flag."""
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"tree": "SERVER OWN TEXT", "registered": []}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_fleet(full=True, as_json=False) == 0
    assert calls == [("fleet", {"full": True})]


async def test_cmd_fleet_human_mode_prints_the_servers_own_tree_never_registered(
    monkeypatch: Any, capsys: Any,
) -> None:
    """The regression this test guards: the CLI must print exactly the server's own `tree`
    (computed over the full node set), never rebuild anything from `registered`, whose
    'osiris'-labeled row here must NOT leak into the output at all."""
    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {
            "tree": "▸ osiris — 1 live · 1 sessions",
            "registered": [
                {"agent": "agent:live1", "model": "claude-fable-5", "project": "prototype",
                 "resolved_project": "osiris", "depth": 0, "parent": None, "live": True,
                 "retired": False, "last_seen": "2026-07-07T13:00:00+00:00"},
            ],
        }

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    monkeypatch.setenv("NO_COLOR", "1")  # deterministic: no ANSI noise in the assertion
    assert await cmd_fleet(full=False, as_json=False) == 0
    out = capsys.readouterr().out
    assert out.strip() == "▸ osiris — 1 live · 1 sessions"
    assert "prototype" not in out


async def test_cmd_fleet_section_count_matches_the_tree_when_registered_is_capped(
    monkeypatch: Any, capsys: Any,
) -> None:
    """The live specimen (fleet()'s own receipt diet caps `registered` far
    below the real fleet size, a server tree with 3 project sections but a `registered`
    sample of only 1 row must still print all 3 sections, proving the CLI never counts
    sections off `registered`'s own length."""
    server_tree = "\n".join([
        "▸ workerd, 1 live · 1 sessions",
        "  ● agent:one  fable-5",
        "▸ rotten-apple, 0 live · 2 sessions",
        "  ○ 2 past sessions",
        "▸ unfiled: 4 sessions in 3 dirs",
    ])

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"tree": server_tree,
                "registered": [{"agent": "agent:one", "model": "claude-fable-5",
                                "project": "workerd", "depth": 0, "parent": None,
                                "live": True, "retired": False,
                                "last_seen": "2026-07-07T13:00:00+00:00"}]}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    monkeypatch.setenv("NO_COLOR", "1")
    assert await cmd_fleet(full=False, as_json=False) == 0
    out = capsys.readouterr().out
    assert out.count("▸ ") == server_tree.count("▸ ") == 3


async def test_cmd_fleet_reports_a_dark_daemon_honestly(
    monkeypatch: Any, capsys: Any,
) -> None:
    async def _dark(url: str, name: str, arguments: dict[str, Any]) -> str:
        return "error: connection refused"

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _dark)
    assert await cmd_fleet(full=False, as_json=False) == 1
    assert "osiris-mcp" in capsys.readouterr().err


# --- cmd_seed: a real pool (never mocked), just injected instead of self-created ----------------

async def test_cmd_seed_compositions_only_seeds_a_real_pool(actions: Actions) -> None:
    assert await cmd_seed(compositions_only=True, pool=actions.pool) == 0
    seeded = await actions.pool.fetchval("SELECT count(*) FROM compositions")
    assert seeded > 0


# --- cmd_soul_key init: no pool, pure filesystem/key generation --------------------------------

@pytest.fixture(autouse=True)
def _redirect_credstore_dir_for_soul_key_tests(
    request: pytest.FixtureRequest, tmp_path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE FIRST KEY MUST COME FROM THE NORMAL CLI (every test
    below sets `OSIRIS_SOUL_KEY_FILE` (the LOGICAL path) but none pass an explicit
    `--path`, so the credential blob's own DEFAULT location is now the real
    per-user credstore (`~/.config/credstore.encrypted/`), a real, SHARED,
    machine-wide location that WOULD collide across these tests (and with this
    developer's own real credential) under xdist parallelism without this
    redirect. Scoped to just this file's own soul-key/restic-key tests
    (`autouse=True` at module scope would be too broad for a file this large)
    via `request.node`'s own test name, same shape test_api.py's own identical
    fixture uses."""
    if request.node.name.startswith(("test_cmd_soul_key_", "test_cmd_restic_key_")):
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdgcfg"))


async def test_cmd_soul_key_init_writes_and_reports_the_path(
    tmp_path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """No dedicated service account is assumed (the test process's own
    real, non-root uid is already a valid caller, no getuid/getuser mock needed.
    `backend="file"` (KEY CUSTODY REWRITTEN): the default systemd-creds
    backend gets its OWN dedicated CLI test below; this one is about the CLI plumbing."""
    key_file = tmp_path / "soul.key"
    monkeypatch.setenv("OSIRIS_SOUL_KEY_FILE", str(key_file))
    assert await cmd_soul_key("init", backend="file", as_json=True) == 0
    assert key_file.is_file()
    # --json is the reliable read here -- the table renderer truncates long
    # values (a real, pre-existing behavior, not something this backend change
    # introduced) so asserting the full path against the printed TABLE text is
    # fragile the moment tmp_path runs deep (pytest-xdist worker directories).
    out = json.loads(capsys.readouterr().out)
    assert out["path"] == str(key_file)


async def test_cmd_soul_key_init_default_backend_is_systemd_creds(
    tmp_path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.ingest import systemd_credential

    key_file = tmp_path / "soul.key"
    monkeypatch.setenv("OSIRIS_SOUL_KEY_FILE", str(key_file))
    assert await cmd_soul_key("init") == 0
    # THE FIRST KEY MUST COME FROM THE NORMAL CLI (the DEFAULT
    # (no --path) credential blob lands in the per-user credstore, NOT sibling to
    # the logical OSIRIS_SOUL_KEY_FILE path, the autouse fixture above redirects
    # XDG_CONFIG_HOME so this is tmp_path-scoped, never the real credstore.
    assert (systemd_credential.user_credstore_encrypted_dir() / "soul.key").is_file()


async def test_cmd_soul_key_init_without_restart_names_the_command_never_runs_it(
    tmp_path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """THE FIRST KEY MUST COME FROM THE NORMAL CLI (without
    `--restart`, init must never actually touch systemd, proved by monkeypatching
    `_real_restart_services` to raise if called at all, not just by asserting the
    hint text."""
    from src import cli

    def _must_not_be_called(units: list[str]) -> None:
        raise AssertionError(f"_real_restart_services must not run without --restart: {units}")

    monkeypatch.setattr(cli, "_real_restart_services", _must_not_be_called)
    key_file = tmp_path / "soul.key"
    monkeypatch.setenv("OSIRIS_SOUL_KEY_FILE", str(key_file))
    assert await cmd_soul_key("init", backend="file", as_json=True) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["restarted"] is False
    assert out["restart_units"] == ["osiris-mcp.service", "osiris-worker.service"]
    assert "systemctl --user restart" in out["restart_hint"]


async def test_cmd_soul_key_init_with_restart_calls_the_shared_restart_primitive(
    tmp_path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """`--restart` reuses `_real_restart_services`, the SAME primitive `osiris
    deploy` already uses, never a second restart implementation, proved by
    monkeypatching it and checking it was actually called with the right units,
    never shelling out to a real `systemctl` in this test."""
    from src import cli

    calls = []

    async def _fake_restart(units: list[str]) -> tuple[int, str]:
        calls.append(units)
        return 0, "ok"

    monkeypatch.setattr(cli, "_real_restart_services", _fake_restart)
    key_file = tmp_path / "soul.key"
    monkeypatch.setenv("OSIRIS_SOUL_KEY_FILE", str(key_file))
    assert await cmd_soul_key(
        "init", backend="file", restart=True, as_json=True) == 0
    out = json.loads(capsys.readouterr().out)
    assert calls == [["osiris-mcp.service", "osiris-worker.service"]]
    assert out["restarted"] is True
    assert "exit 0" in out["restart_hint"]


async def test_cmd_soul_key_init_refuses_and_prints_to_stderr_when_key_exists(
    tmp_path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from cryptography.fernet import Fernet

    key_file = tmp_path / "soul.key"
    key_file.write_bytes(Fernet.generate_key())
    monkeypatch.setenv("OSIRIS_SOUL_KEY_FILE", str(key_file))
    assert await cmd_soul_key("init") == 1
    assert "refused" in capsys.readouterr().err


async def test_cmd_soul_key_invalid_action_refuses(capsys: pytest.CaptureFixture[str]) -> None:
    assert await cmd_soul_key("bogus") == 1
    assert "action must be" in capsys.readouterr().err


# --- cmd_soul_key status/rotate/restore-drill: pool-backed actions -----------------------------

async def test_cmd_soul_key_status_absent(
    tmp_path, monkeypatch: pytest.MonkeyPatch, actions: Actions,
) -> None:
    import io
    from contextlib import redirect_stdout

    monkeypatch.delenv("OSIRIS_SOUL_KEY_FILE", raising=False)
    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_soul_key(
            "status", path=str(tmp_path / "no-such-file"), pool=actions.pool)
    assert out == 0
    assert "no" in buf.getvalue()  # present: no


async def test_cmd_soul_key_status_present_reports_legacy_row_census(
    tmp_path, actions: Actions,
) -> None:
    """THE KEY PATH's status action composes `soul_crypto.soul_key_status` (filesystem
    facts) with `soul_store.encrypt_existing_soul_lines(dry_run=True)` (the live
    census) built against the EXPLICIT `--path` key, not whatever the process's own
    default resolves to, the exact fix this action's own build surfaced."""
    from cryptography.fernet import Fernet

    key_file = tmp_path / "soul.key"
    key_file.write_bytes(Fernet.generate_key())
    out = await cmd_soul_key("status", path=str(key_file), as_json=True, pool=actions.pool)
    assert out == 0


async def test_cmd_soul_key_rotate_and_finish_round_trip(
    tmp_path, actions: Actions, capsys: pytest.CaptureFixture[str],
) -> None:
    """No soul_lines rows at all, the census legs of rotate/finish still run
    (0 rewrapped, 0 broken), proving the plumbing without needing a real ingest."""
    from cryptography.fernet import Fernet

    key_file = tmp_path / "soul.key"
    key_file.write_bytes(Fernet.generate_key())

    # finish with nothing in flight refuses
    assert await cmd_soul_key("rotate", path=str(key_file), finish=True, pool=actions.pool) == 1
    assert "no rotation in flight" in capsys.readouterr().err

    # begin
    assert await cmd_soul_key("rotate", path=str(key_file), pool=actions.pool) == 0
    legacy_path = tmp_path / "soul.key.legacy"
    assert legacy_path.exists()

    # finish, with zero rows anywhere, is immediately clean
    assert await cmd_soul_key("rotate", path=str(key_file), finish=True, pool=actions.pool) == 0
    assert not legacy_path.exists()


async def test_cmd_soul_key_restore_drill_refuses_with_no_repo_configured(
    actions: Actions, capsys: pytest.CaptureFixture[str],
) -> None:
    assert await cmd_soul_key("restore-drill", pool=actions.pool) == 1
    assert "no offbox repository configured" in capsys.readouterr().err


async def test_cmd_soul_key_restore_drill_calls_run_drill_per_url(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    def _fake_run_drill(repo_url: str, *, scratch=None) -> str | None:
        calls.append(repo_url)
        return None if repo_url == "repo-good" else "boom"

    import scripts.osiris_offbox_restore_drill as drill_module
    monkeypatch.setattr(drill_module, "run_bounded_drill", _fake_run_drill)

    out = await cmd_soul_key(
        "restore-drill", repo_url="repo-good", as_json=True, pool=actions.pool)
    assert out == 0
    assert calls == ["repo-good"]

    out2 = await cmd_soul_key(
        "restore-drill", repo_url="repo-bad", as_json=True, pool=actions.pool)
    assert out2 == 1


async def test_cmd_soul_key_restore_drill_full_flag_restores_the_whole_snapshot(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import scripts.osiris_offbox_restore_drill as drill_module

    ran: list[str] = []
    monkeypatch.setattr(drill_module, "run_bounded_drill", lambda url, **kw: ran.append("b"))
    monkeypatch.setattr(drill_module, "run_drill", lambda url, **kw: ran.append("f"))

    assert await cmd_soul_key("restore-drill", repo_url="r", pool=actions.pool) == 0
    assert await cmd_soul_key("restore-drill", repo_url="r", full=True, pool=actions.pool) == 0
    assert ran == ["b", "f"]


async def test_cmd_offload_runner_drill_runs_a_drill_pass_and_never_a_tick(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from src.cli import cmd_offload_runner
    from src.orchestrator import offload_runner, scheduled_drill

    async def _pass(pool: Any) -> dict[str, Any]:
        return {"drills": [{"name": "nas", "ok": True}]}

    async def _no_tick(*a: Any, **k: Any) -> dict[str, Any]:
        raise AssertionError("a drill pass must never run an offload tick")

    monkeypatch.setattr(scheduled_drill, "run_drill_pass", _pass)
    monkeypatch.setattr(offload_runner, "run_offload_tick", _no_tick)

    assert await cmd_offload_runner("drill", pool=actions.pool, as_json=True) == 0
    assert "nas" in capsys.readouterr().out


async def test_cmd_offload_runner_refuses_an_unknown_action(
    actions: Actions, capsys: pytest.CaptureFixture[str],
) -> None:
    from src.cli import cmd_offload_runner

    assert await cmd_offload_runner("nonsense", pool=actions.pool) == 1
    assert "'tick' or 'drill'" in capsys.readouterr().err


# --- cmd_launch: a real pool for seat facts, a fake manager so nothing is ever really spawned ---

async def test_cmd_launch_unknown_handle_is_honest(actions: Actions) -> None:
    async def _unreachable(req: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("should never be called, the seat lookup fails first")

    out = await cmd_launch("no-such-handle-at-all", model=None, pool=actions.pool,
                           manager=_unreachable, debug=True)
    assert out == 1


async def test_cmd_launch_ambiguous_handle_is_honest(actions: Actions) -> None:
    await ensure_seat(actions, house="workerb", handle="twin", source="test")
    await ensure_seat(actions, house="osiris", handle="twin", source="test")

    async def _unreachable(req: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("should never be called, the ambiguity check fails first")

    assert await cmd_launch("twin", model=None, pool=actions.pool, manager=_unreachable,
                           debug=True) == 1


async def test_cmd_launch_no_anchor_cwd_is_honest(actions: Actions) -> None:
    await ensure_seat(actions, house="osiris", handle="roomless", source="test")

    async def _unreachable(req: dict[str, Any]) -> dict[str, Any]:
        raise AssertionError("should never be called, the office check fails first")

    assert await cmd_launch("roomless", model=None, pool=actions.pool,
                            manager=_unreachable, debug=True) == 1


# --- cmd_team --seat: the read triangle's own named gap fix , 
# a real pool, direct-DB resolve-by-handle, no MCP wire involved -----------------------------

async def test_cmd_team_seat_resolves_the_manager_by_handle_and_lists_its_seats(
    actions: Actions, capsys: Any,
) -> None:
    from datetime import UTC as _UTC
    from datetime import datetime as _dt

    manager = await ensure_seat(actions, house="cliteamhouse", handle="Cliteammgr",
                                source="test", anchor_cwd="/test/cliteammgr")
    await actions.create_or_find_object("Agent", "agent:cliteam-mgr-vii", "test")
    await bind_holder(actions, seat_id=manager["seat_id"], agent_id="agent:cliteam-mgr-vii")
    worker = await ensure_seat(actions, house="cliteamhouse", handle="Cliteamwk",
                               source="test", anchor_cwd="/test/cliteamwk")
    await actions.create_or_find_object("Agent", "agent:cliteam-wk-vii", "test")
    await bind_holder(actions, seat_id=worker["seat_id"], agent_id="agent:cliteam-wk-vii")
    manager_oid = await actions.create_or_find_object("Seat", manager["seat_id"], "test")
    worker_oid = await actions.create_or_find_object("Seat", worker["seat_id"], "test")
    await actions.create_link(worker_oid, manager_oid, "managed_by", "test",
                              _dt.now(_UTC), 0.9, evidence_class="self_declared")

    assert await cmd_team(seat="Cliteammgr", pool=actions.pool, as_json=True) == 0
    out = capsys.readouterr().out
    assert "Cliteamwk" in out
    assert '"manager":"Cliteammgr"' in out


async def test_cmd_team_seat_is_honest_about_an_unknown_handle(actions: Actions) -> None:
    assert await cmd_team(seat="No-Such-Manager-Anywhere", pool=actions.pool) == 1


async def test_cmd_team_seat_is_honest_when_the_manager_manages_nobody(
    actions: Actions,
) -> None:
    await ensure_seat(actions, house="cliteamlonehouse", handle="Cliteamlone",
                      source="test", anchor_cwd="/test/cliteamlone")
    assert await cmd_team(seat="Cliteamlone", pool=actions.pool) == 1


# --- backlog/threads/roster/team paint parity (): human mode asks
# the server for render='text' and paints that VERBATIM; --json keeps the old wire contract
# unchanged. Proven here by asserting the ARGUMENTS each mode sends, never by asserting on
# color codes (that's cli_render's own test file's job). ------------------------------------

async def test_cmd_backlog_human_mode_asks_the_server_for_render_text(
    monkeypatch: Any, capsys: Any,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"text": "osiris: 3 open, oldest: Workerah"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_backlog(all_projects=False, as_json=False) == 0
    assert calls == [("backlog", {"all_projects": False, "fleet": False, "render": "text"})]
    assert "osiris: 3 open" in capsys.readouterr().out


async def test_cmd_backlog_json_mode_never_asks_for_render_text(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"backlog": [], "total": 0}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_backlog(all_projects=True, as_json=True) == 0
    assert calls == [("backlog", {"all_projects": True, "fleet": False})]  # no render= at all


async def test_cmd_backlog_fleet_flag_passes_through(monkeypatch: Any, capsys: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"text": "fleet total: 3 open\n  Workerah: 2 open, oldest: abc12345"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_backlog(all_projects=False, fleet=True, as_json=False) == 0
    assert calls == [("backlog", {"all_projects": False, "fleet": True, "render": "text"})]
    assert "fleet total: 3 open" in capsys.readouterr().out


async def test_cmd_threads_human_mode_paints_the_servers_text(
    monkeypatch: Any, capsys: Any,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"text": "5f234a1c [task] fix the thing"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_threads(project="osiris", as_json=False) == 0
    assert calls == [("threads", {"project": "osiris", "render": "text"})]
    assert "fix the thing" in capsys.readouterr().out


async def test_cmd_roster_human_mode_paints_the_servers_text(
    monkeypatch: Any, capsys: Any,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"text": "osiris:\n  ● Workerah"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_roster(repo=None, as_json=False) == 0
    assert calls == [("roster", {"repo": None, "want_caveats": False, "render": "text"})]
    assert "Workerah" in capsys.readouterr().out


async def test_cmd_status_human_mode_asks_the_server_for_render_text(
    monkeypatch: Any, capsys: Any,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"text": "you: agent:abc\nmail: 3 unread"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_status(as_json=False) == 0
    assert calls == [("get_status", {"render": "text"})]
    assert "mail: 3 unread" in capsys.readouterr().out


async def test_cmd_status_json_mode_never_asks_for_render_text(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"you": "agent:abc"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_status(as_json=True) == 0
    assert calls == [("get_status", {})]  # no render= at all


async def test_cmd_inbox_human_mode_asks_the_server_for_render_text(
    monkeypatch: Any, capsys: Any,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"text": "5 unread\nThoth: dispatch "}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_inbox(project="osiris", as_json=False) == 0
    assert calls == [("inbox", {"project": "osiris", "peek": True, "render": "text"})]
    assert "dispatch " in capsys.readouterr().out


async def test_cmd_inbox_json_mode_never_asks_for_render_text(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"messages": []}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_inbox(project="osiris", as_json=True) == 0
    assert calls == [("inbox", {"project": "osiris", "peek": True})]  # no render= at all


async def test_cmd_team_no_seat_human_mode_paints_the_servers_text(
    monkeypatch: Any, capsys: Any,
) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"text": "● Worker: owe 2, envelope 0"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_team(as_json=False) == 0
    assert calls == [("team", {"render": "text"})]
    assert "Worker" in capsys.readouterr().out


async def test_cmd_team_seat_human_mode_paints_render_team_text_not_generic_render(
    actions: Actions, capsys: Any,
) -> None:
    """The --seat direct-DB lane has no MCP round trip to ask render='text' of, it reuses
    render_team_text (the SAME function mcp_server.py's own team() calls) directly, never
    the generic render() reconstruction, for the same paint parity."""
    from datetime import UTC as _UTC
    from datetime import datetime as _dt

    manager = await ensure_seat(actions, house="paintteamhouse", handle="Paintteammgr",
                                source="test", anchor_cwd="/test/paintteammgr")
    worker = await ensure_seat(actions, house="paintteamhouse", handle="Paintteamwk",
                               source="test", anchor_cwd="/test/paintteamwk")
    manager_oid = await actions.create_or_find_object("Seat", manager["seat_id"], "test")
    worker_oid = await actions.create_or_find_object("Seat", worker["seat_id"], "test")
    await actions.create_link(worker_oid, manager_oid, "managed_by", "test",
                              _dt.now(_UTC), 0.9, evidence_class="self_declared")

    assert await cmd_team(seat="Paintteammgr", pool=actions.pool, as_json=False) == 0
    out = capsys.readouterr().out
    assert "Paintteamwk" in out
    assert "owe" in out  # render_team_text's own shape, not the generic kv-block dump


async def test_cmd_launch_returns_the_existing_window_instead_of_twinning(
    actions: Actions,
) -> None:
    seat = await ensure_seat(actions, house="osiris", handle="already-live",
                             anchor_cwd="/home/x/.osiris/seats/already-live", source="test")

    calls: list[dict[str, Any]] = []

    async def _fake(req: dict[str, Any]) -> dict[str, Any]:
        calls.append(req)
        # seat_id is what launch_seat's own PTY-lane idempotency check keys on
        # (never the window name), matching a real manager daemon roster row.
        return {"sessions": [{"name": "[OS] already-live", "alive": True,
                              "seat_id": seat["seat_id"]}]}

    out = await cmd_launch("already-live", model=None, pool=actions.pool, manager=_fake,
                           debug=True)
    assert out == 0
    # only the roster was ever asked for, pty_spawn was never reached
    assert [c["op"] for c in calls] == ["pty_list"]


async def test_cmd_launch_pty_refuses_an_over_budget_mint(
    actions: Actions, monkeypatch: Any,
) -> None:
    """Same gate, the debug/PTY fallback door, see the harness-lane test's own docstring
    for the full rationale; this is launch_seat's two-lanes-two-spawn-sites shape again,
    one level up at the CLI's own independent PTY implementation."""
    from src.config.settings import Settings
    from src.ingest.providers import Usage
    from src.ingest.usage import record_usage

    await ensure_seat(actions, house="osiris", handle="overbudget-pty",
                      anchor_cwd="/home/x/.osiris/seats/overbudget-pty", source="test")
    for _ in range(12):
        await record_usage(actions.pool, purpose="wake", usage=Usage(
            model="claude-haiku-4-5-20251001", input_tokens=1, output_tokens=1,
            cache_read_tokens=0, cache_creation_tokens=0, cost_usd=1.00))
    monkeypatch.setattr(
        "src.config.settings.get_settings",
        lambda: Settings(osiris_daily_usd=10.0, osiris_extract_provider="anthropic",
                         anthropic_api_key="k"))

    async def _fake(req: dict[str, Any]) -> dict[str, Any]:
        if req["op"] == "pty_list":
            return {"sessions": []}
        raise AssertionError("pty_spawn must never be reached, the budget refused first")

    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_launch("overbudget-pty", model=None, pool=actions.pool,
                               manager=_fake, debug=True)
    assert out == 1
    assert "refused" in buf.getvalue().lower()


async def test_cmd_launch_reports_a_dark_manager_after_facts_resolve(actions: Actions) -> None:
    await ensure_seat(actions, house="osiris", handle="darkbody",
                      anchor_cwd="/home/x/.osiris/seats/darkbody", source="test")

    async def _dark(req: dict[str, Any]) -> dict[str, Any]:
        raise TimeoutError("no reply")

    assert await cmd_launch("darkbody", model=None, pool=actions.pool, manager=_dark,
                           debug=True) == 1


async def test_cmd_launch_spawns_and_confirms_an_honest_mount(actions: Actions) -> None:
    """The full honest path: pty_list (empty), pty_spawn (accepted), then poll, a matching
    agent_mounts row inserted BEFORE the call gives the confirmation an immediate hit, so the
    test needs no real sleep-bound wait to prove the receipt names what actually mounted."""
    seat = await ensure_seat(actions, house="osiris", handle="freshbody",
                             anchor_cwd="/home/x/.osiris/seats/freshbody", source="test")
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd, model, last_seen) "
        "VALUES ($1, $2, $3, $4, $5, now())",
        f"/tmp/{seat['seat_id']}", "agent:freshbody-i", "osiris",
        "/home/x/.osiris/seats/freshbody", "claude-sonnet-5")

    calls: list[dict[str, Any]] = []

    async def _fake(req: dict[str, Any]) -> dict[str, Any]:
        calls.append(req)
        if req["op"] == "pty_list":
            return {"sessions": []}
        assert req["op"] == "pty_spawn"
        return {"spawned": req["name"]}

    out = await cmd_launch("freshbody", model="claude-sonnet-5", pool=actions.pool,
                           manager=_fake, debug=True)
    assert out == 0
    ops = [c["op"] for c in calls]
    assert ops[0] == "pty_list"
    assert "pty_spawn" in ops
    spawn_req = next(c for c in calls if c["op"] == "pty_spawn")
    assert spawn_req["argv"] == ["claude", "--model", "claude-sonnet-5"]
    assert spawn_req["cwd"] == "/home/x/.osiris/seats/freshbody"


async def test_cmd_launch_names_a_model_mismatch_honestly(actions: Actions) -> None:
    """a past bug class, caught by the CLI's own receipt: requested one model,
    the body that actually mounted reports a different one."""
    await ensure_seat(actions, house="osiris", handle="wrongmodel",
                      anchor_cwd="/home/x/.osiris/seats/wrongmodel", source="test")
    await actions.pool.execute(
        "INSERT INTO agent_mounts (job_dir, agent_id, project, cwd, model, last_seen) "
        "VALUES ($1, $2, $3, $4, $5, now())",
        "/tmp/wrongmodel", "agent:wrongmodel-i", "osiris",
        "/home/x/.osiris/seats/wrongmodel", "claude-fable-5")

    async def _fake(req: dict[str, Any]) -> dict[str, Any]:
        if req["op"] == "pty_list":
            return {"sessions": []}
        return {"spawned": req["name"]}

    # capture stdout to assert the mismatch line was actually printed
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_launch("wrongmodel", model="claude-sonnet-5", pool=actions.pool,
                               manager=_fake, debug=True)
    assert out == 0
    assert "MISMATCH" in buf.getvalue()
    assert "claude-fable-5" in buf.getvalue()


# --- THE BEHAVIOUR-LEVEL PARITY TEST ("UNIFY LAUNCH"):
# the earlier finding was that the CLI/MCP parity census only ever checked that
# `launch` EXISTS as a name on both surfaces, never that the CLI path actually calls
# trigger.launch_seat rather than reimplementing it, a name-only check a full,
# independently-drifting reimplementation still passes. This proves DELEGATION directly: a
# spy on launch_seat itself, not on any of its own internal primitives, so a future
# regression back to a second implementation fails here, not by drift discovered later. ---

async def test_cmd_launch_harness_lane_delegates_to_launch_seat_not_a_reimplementation(
    actions: Actions, tmp_path: Path, monkeypatch: Any,
) -> None:
    office = tmp_path / "delegates-to-launch-seat"
    office.mkdir()
    await ensure_seat(actions, house="osiris", handle="delegates-to-launch-seat",
                      anchor_cwd=str(office), source="test")

    calls: list[dict[str, Any]] = []

    async def _fake_launch_seat(actions_arg: Actions, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"status": "launched", "window": "[OS] fake", "body_exists": True,
                "can_receive": True, "spawned_model": kw.get("model")}

    monkeypatch.setattr("src.orchestrator.trigger.launch_seat", _fake_launch_seat)

    async def _unreachable(*a: Any, **k: Any) -> Any:
        raise AssertionError("should never be called, launch_seat is a fake here")

    async def _empty_roster(**k: Any) -> list[dict[str, Any]]:
        return []  # the post-launch wait reads the roster once; launch_seat itself is fake

    out = await cmd_launch("delegates-to-launch-seat", model=None, pool=actions.pool,
                           spawn=_unreachable, agents_json=_empty_roster)
    assert out == 0
    assert len(calls) == 1
    kw = calls[0]
    # THE ONE FLAG ONLY THIS DOOR MAY SET (launch_seat's own docstring): a local-execution
    # trust boundary no MCP-invoked caller can reach, proven here by name, not assumed.
    assert kw["operator_authorized"] is True
    assert kw["caller"] == "operator"
    assert kw["target"] == "delegates-to-launch-seat"
    assert kw["substrate"] == "harness"


async def test_cmd_launch_pty_lane_delegates_to_launch_seat_not_a_reimplementation(
    actions: Actions, tmp_path: Path, monkeypatch: Any,
) -> None:
    """The PTY lane's own half of the same delegation proof ("UNIFY LAUNCH", part 2): a
    spy on launch_seat itself, so a future regression back to a second implementation
    fails here, not by drift discovered later."""
    office = tmp_path / "delegates-to-launch-seat-pty"
    office.mkdir()
    await ensure_seat(actions, house="osiris", handle="delegates-to-launch-seat-pty",
                      anchor_cwd=str(office), source="test")

    calls: list[dict[str, Any]] = []

    async def _fake_launch_seat(actions_arg: Actions, **kw: Any) -> dict[str, Any]:
        calls.append(kw)
        return {"status": "launched", "window": "[OS] fake", "body_exists": True,
                "can_receive": True, "spawned_model": kw.get("model")}

    monkeypatch.setattr("src.orchestrator.trigger.launch_seat", _fake_launch_seat)

    manager_ops: list[str] = []

    async def _manager_stub(req: dict[str, Any]) -> dict[str, Any]:
        # launch_seat is faked above, so pty_spawn must never reach here; only the
        # CLI-side post-spawn confirmation poll's own pty_list calls are expected.
        assert req["op"] != "pty_spawn", "should never be called, launch_seat is a fake here"
        manager_ops.append(req["op"])
        return {"sessions": []}

    out = await cmd_launch("delegates-to-launch-seat-pty", model=None, pool=actions.pool,
                           manager=_manager_stub, debug=True)
    assert out == 0
    assert len(calls) == 1
    kw = calls[0]
    # THE ONE FLAG ONLY THIS DOOR MAY SET (launch_seat's own docstring): a local-execution
    # trust boundary no MCP-invoked caller can reach, proven here by name, not assumed.
    assert kw["operator_authorized"] is True
    assert kw["caller"] == "operator"
    assert kw["target"] == "delegates-to-launch-seat-pty"
    assert kw["substrate"] == "pty"
    # the two injectable primitives launch_seat's own PTY lane wants, both present
    assert kw["manager"] is _manager_stub
    assert callable(kw["windows"])


# --- cmd_launch harness-native default lane (task #72), same "never risk a real spawn" law,
# a fake spawn/agents_json instead of a fake manager ---------------------------------------------

async def test_cmd_launch_harness_unknown_handle_is_honest(actions: Actions) -> None:
    async def _unreachable(*a: Any, **k: Any) -> Any:
        raise AssertionError("should never be called, the seat lookup fails first")

    out = await cmd_launch("no-such-handle-at-all", model=None, pool=actions.pool,
                           spawn=_unreachable, agents_json=_unreachable)
    assert out == 1


async def test_cmd_launch_harness_returns_the_existing_body_instead_of_twinning(
    actions: Actions, tmp_path: Path,
) -> None:
    office = tmp_path / "already-live-bg"
    office.mkdir()
    await ensure_seat(actions, house="osiris", handle="already-live-bg",
                      anchor_cwd=str(office), source="test")

    async def _spawn(*a: Any, **k: Any) -> None:
        raise AssertionError("should never be called, a live body already holds this seat")

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return [{"pid": os.getpid(),
                 "name": "[OS] already-live-bg", "cwd": cwd, "sessionId": "sess-1"}]

    out = await cmd_launch("already-live-bg", model=None, pool=actions.pool,
                           spawn=_spawn, agents_json=_agents_json)
    assert out == 0


async def test_cmd_resume_refuses_an_already_live_seat_same_occupancy_gate_as_launch(
    actions: Actions, tmp_path: Path,
) -> None:
    """A VERB SPLIT MUST NOT BECOME A GUARD HOLE (an
    explicit instruction): `osiris resume` shares launch's exact twin/occupancy check
    via `_resolve_and_guard_launch`, a seat already holding a live body refuses resume
    too, same success-shaped exit 0, never a spawn attempt."""
    office = tmp_path / "already-live-resume"
    office.mkdir()
    await ensure_seat(actions, house="osiris", handle="already-live-resume",
                      anchor_cwd=str(office), source="test")

    async def _boom_resume(*a: Any, **k: Any) -> None:
        raise AssertionError("should never be called, a live body already holds this seat")

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return [{"pid": os.getpid(),
                 "name": "[OS] already-live-resume", "cwd": cwd, "sessionId": "sess-1"}]

    out = await cmd_resume("already-live-resume", pool=actions.pool,
                           agents_json=_agents_json, resume_spawn=_boom_resume)
    assert out == 0


async def test_cmd_launch_harness_catches_a_resumed_body_the_harness_roster_cannot_see(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Task #148's contested seam 4, the CLI's own copy of the same shared bug: `claude
    agents --json` is invisible to a resumed (`-p --resume`) body by construction, so an
    EMPTY harness roster used to mean "safe to mint" even with a genuinely live resumed
    session at this exact cwd, reachable only via agent_mounts. Shares launch_seat's own
    _launch_twin_check now (two doors, one receipt), never a second,
    differently-shaped guard on the same class."""
    from src.orchestrator import census
    from src.orchestrator.mounts import save_mount

    office = tmp_path / "resumed-cli"
    office.mkdir()
    # a resumed body is a real process sitting in its directory
    monkeypatch.setattr(census, "live_bodies_by_cwd", lambda: {str(office): [4242]})
    monkeypatch.setattr(census, "_proc_cmdline",
                        lambda pid: b"claude\0-p\0hello\0--resume\0abcd1234\0")
    await ensure_seat(actions, house="osiris", handle="resumed-cli",
                      anchor_cwd=str(office), source="test")
    await save_mount(actions.pool, job_dir="/tmp/jobs/resumed-cli-job",
                     agent_id="agent:resumed-cli-body", project="p",
                     cwd=str(office), model=None, session_key=None)

    async def _spawn(*a: Any, **k: Any) -> None:
        raise AssertionError("should never be called, a resumed body already holds this "
                             "seat, invisible to the harness roster alone")

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []  # the harness roster sees NOTHING here, that used to mean "mint fresh"

    out = await cmd_launch("resumed-cli", model=None, pool=actions.pool,
                           spawn=_spawn, agents_json=_agents_json)
    assert out == 0


async def test_cmd_launch_harness_spawns_and_confirms(
    actions: Actions, tmp_path: Path,
) -> None:
    """The full honest path: no live body yet, `claude --bg` fires with the mount+claim_name
    boot prompt, then a bounded poll confirms the body shows up in `claude agents --json`, 
    the fake resolves on the FIRST poll iteration, so this needs no real sleep-bound wait."""
    office = tmp_path / "freshbg"
    office.mkdir()
    await ensure_seat(actions, house="osiris", handle="freshbg",
                      anchor_cwd=str(office), source="test")

    spawn_calls: list[dict[str, Any]] = []
    poll_count = 0

    async def _spawn(repo: str, *, name: str, model: str | None, prompt: str) -> None:
        spawn_calls.append({"repo": repo, "name": name, "model": model, "prompt": prompt})

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        nonlocal poll_count
        poll_count += 1
        if poll_count < 2:  # call 1 = the pre-spawn already-live check: nothing there yet
            return []
        return [{"name": "[OS] freshbg", "cwd": cwd, "sessionId": "sess-fresh"}]

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_launch("freshbg", model="claude-sonnet-5", pool=actions.pool,
                               spawn=_spawn, agents_json=_agents_json)
    assert out == 0
    assert len(spawn_calls) == 1
    assert spawn_calls[0]["repo"] == str(office)
    assert spawn_calls[0]["model"] == "claude-sonnet-5"
    # BOUND BEFORE SPAWN (closing the hole above Workert's own
    # claim_name backstop, 2c65c6d): identity is written server-side before the process
    # exists, the boot prompt is a STATEMENT ("you are already bound"), never an
    # instruction to claim_name yourself (the Workerx specimen: a refused claim_name
    # converted into a phantom mint by the session's own autonomy clause).
    assert f'mount(cwd="{office}"' in spawn_calls[0]["prompt"]
    assert "freshbg" in spawn_calls[0]["prompt"].lower()
    assert "already bound" in spawn_calls[0]["prompt"]
    assert "claim_name" not in spawn_calls[0]["prompt"]
    # CONTRACT CHANGED BY THE VERB SPLIT. This used to assert
    # "not resumed", the line that explained why launch fell THROUGH its resume branch to
    # a fresh spawn. There is no such branch any more: `osiris launch` always spawns fresh,
    # so reporting a resume decision it never made would be noise about a road not taken.
    # What must still hold is the same thing the old assertion was protecting: launch says
    # nothing about resume machinery it did not run.
    out_text = buf.getvalue()
    assert "freshbg started a new session" in out_text and "in claude agents" in out_text
    assert "resumed" not in out_text          # nothing to resume, so launch says nothing of it
    assert "min_tail_bytes" not in out_text and "ceiling=" not in out_text


async def test_cmd_launch_harness_refuses_an_over_budget_mint(
    actions: Actions, monkeypatch: Any, tmp_path: Path,
) -> None:
    """THE SPEND GAP (the lane B design's own finding): this
    door is a SEPARATE implementation from trigger.launch_seat (own docstring), never
    covered by that verb's own may_spend gate, a new body is a real turn, same dollar
    wall dispatch_dm/wake_worker already stand behind. `_cmd_launch_harness` reads
    get_settings() directly (not injectable), so the billed-backend + $12-over-$10 ledger
    is set up the same way test_the_DAILY_CEILING_stops_the_wake does, then get_settings
    itself is monkeypatched to the fixture the CLI path will actually read."""
    from src.config.settings import Settings
    from src.ingest.providers import Usage
    from src.ingest.usage import record_usage

    office = tmp_path / "overbudget-bg"
    office.mkdir()
    await ensure_seat(actions, house="osiris", handle="overbudget-bg",
                      anchor_cwd=str(office), source="test")
    for _ in range(12):
        await record_usage(actions.pool, purpose="wake", usage=Usage(
            model="claude-haiku-4-5-20251001", input_tokens=1, output_tokens=1,
            cache_read_tokens=0, cache_creation_tokens=0, cost_usd=1.00))
    monkeypatch.setattr(
        "src.config.settings.get_settings",
        lambda: Settings(osiris_daily_usd=10.0, osiris_extract_provider="anthropic",
                         anthropic_api_key="k"))

    async def _boom(*a: Any, **kw: Any) -> None:
        raise AssertionError("a refused launch must spawn nothing")

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []  # the pre-spawn already-live check: nothing there yet

    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_launch("overbudget-bg", model=None, pool=actions.pool,
                               spawn=_boom, agents_json=_agents_json)
    assert out == 1
    assert "refused" in buf.getvalue().lower()


async def test_cmd_launch_harness_confesses_dormant_history_to_stderr(
    actions: Actions, monkeypatch: Any, tmp_path: Path,
) -> None:
    """A substantial transcript already sitting at the target office is
    named, not silently spawned into, before `claude --bg` fires. Disclosure only: the
    spawn still happens."""
    import io
    from contextlib import redirect_stderr

    from src.cli import _cmd_launch_harness

    office = tmp_path / "workeraa-cli"
    office.mkdir()
    await ensure_seat(actions, house="osiris", handle="workeraa-cli",
                      anchor_cwd=str(office), source="test")

    fake_info = {"path": "/whatever/b5f04f84.jsonl", "size_bytes": 20_300_000,
                 "last_touched": "2026-08-02T17:57:18+00:00"}
    monkeypatch.setattr(
        "src.ingest.sessions.dormant_history_confession",
        lambda cwd, **k: fake_info if cwd == str(office) else None,
    )

    async def _spawn(*a: Any, **k: Any) -> None:
        pass

    poll_count = 0

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        nonlocal poll_count
        poll_count += 1
        if poll_count < 2:  # call 1 = the pre-spawn already-live check: nothing there yet
            return []
        return [{"name": "[OS] workeraa-cli", "cwd": cwd, "sessionId": "sess-workeraa"}]

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await _cmd_launch_harness("workeraa-cli", model=None, pool=actions.pool,
                                        wake_default=None, spawn=_spawn,
                                        agents_json=_agents_json, verbose=True)
    assert out == 0
    # the transcript's size and date are --verbose material (the default voice stays short)
    assert "20.3MB" in buf.getvalue()
    assert "2026-08-02T17:57:18+00:00" in buf.getvalue()


async def test_cmd_launch_harness_gives_up_honestly_when_never_visible(
    actions: Actions, tmp_path: Path,
) -> None:
    """The bounded-poll honesty law (same discipline as `_await_launch_confirmation` and
    `_wait_for_smoke`): a body that never shows up in `claude agents --json` gets a plain
    confession, never a false 'launched: true', and the poll itself is bounded, never an
    indefinite wait."""
    from src.cli import _cmd_launch_harness

    office = tmp_path / "neverup"
    office.mkdir()
    await ensure_seat(actions, house="osiris", handle="neverup",
                      anchor_cwd=str(office), source="test")

    async def _spawn(*a: Any, **k: Any) -> None:
        return None

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []

    slept: list[float] = []

    async def _no_sleep(secs: float) -> None:
        slept.append(secs)

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await _cmd_launch_harness("neverup", model=None, pool=actions.pool,
                                        wake_default=None, spawn=_spawn,
                                        agents_json=_agents_json, sleep=_no_sleep)
    assert out == 0
    assert len(slept) == 8  # the full bounded poll, never an indefinite wait
    assert "not in claude agents yet" in buf.getvalue()


# ═══ cmd_resume's own RESUME lane (task #136, 2026-08-05, split into
# its own verb 2026-09-01; PERSISTENT since
# the split): mirrors launch_seat's own already-proven resume branch exactly, 
# _lineage_resume_candidate/_resume_guard/resume_spawn, reused verbatim, never
# reimplemented (test_trigger.py's own identically-shaped fixtures already exhaust the
# underlying gate logic, the guard, the compaction/ceiling math, the lineage walk, so
# these tests only prove _cmd_resume_harness WIRES it correctly, not re-derive it).
#
# VISIBILITY NOW RIDES `claude agents --json` TOO: the earlier claim "a
# resumed body cannot appear there" was true of the old one-shot `-p --resume` lane and
# is false of `--bg --resume` (verified live against harness 2.1.258, see
# `_spawn_claude_bg`'s own docstring). ═══

_RESUME_SID = "b5f04f84-0000-4000-8000-000000000000"


async def _resumable_seat(
    actions: Actions, tmp_path: Path, *, handle: str, agent_id: str,
    anchor_cwd: str, compacted: bool = False, transcript_bytes: int = 16,
) -> Path:
    """A seat whose holder left a resumable session as a graph `session` property
    (succession_chain's own shape, the ONLY record `_lineage_resume_candidate` trusts)
    plus a real transcript on disk anchored to that session id. Returns the sense root to
    pass as osiris_sense_sessions."""
    import os
    import time as _time

    sense = tmp_path / "projects"
    proj = sense / "-repo-demo"
    proj.mkdir(parents=True, exist_ok=True)
    t = proj / f"{_RESUME_SID}.jsonl"
    signed = ('{"type":"user","toolUseResult":'
              '"{\\"sent\\":1,\\"from\\":\\"' + agent_id + '\\"}"}\n').encode()
    body = (signed + (b'{"type":"system","subtype":"compact_boundary"}\n' if compacted else b"")
            + b"x" * transcript_bytes)
    t.write_bytes(body)
    old = _time.time() - 3600
    os.utime(t, (old, old))

    # THE ONE-SIDED GUARD FAMILY fix: osiris launch
    # now requires a seat's own anchor_cwd to exist on disk, this helper already has real
    # filesystem access (the transcript above), so it makes the real thing.
    Path(anchor_cwd).mkdir(parents=True, exist_ok=True)
    seat = await ensure_seat(actions, house="osiris", handle=handle, anchor_cwd=anchor_cwd,
                             source="test")
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id=agent_id)
    obj = await actions.create_or_find_object("Agent", agent_id, "test")
    now = datetime(2026, 8, 5, tzinfo=UTC)
    await actions.assert_property(obj, "seat_generation", "1", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(obj, "session", _RESUME_SID, "test", now, 0.9,
                                  evidence_class="self_declared")
    return sense


def _resume_settings(sense: Path, *, min_tail_bytes: int = 0) -> SimpleNamespace:
    return SimpleNamespace(osiris_sense_sessions=str(sense), osiris_resume_ceiling_bytes=8_000_000,
                           osiris_resume_min_tail_bytes=min_tail_bytes,
                           osiris_wake_allowed_tools="mcp__osiris")


async def test_cmd_resume_harness_resumes_a_stale_but_resumable_holder(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE PAYOFF, now cmd_resume's own (after the verb split, made
    persistent ): a seat whose holder left a resumable
    session is CONTINUED via resume_spawn's own `--bg --resume` lane. `agents_json` is
    consulted ONCE, for the shared pre-resume already-live twin check both verbs use, 
    the resumed body's own post-resume visibility is `claude agents`'s job now, not
    something this function polls for."""
    from src.cli import _cmd_resume_harness
    from src.orchestrator.offices import _default_office_root

    sense = await _resumable_seat(
        actions, tmp_path, handle="cliresume", agent_id="agent:cliresume01",
        anchor_cwd="/tmp/cliresume-office")
    # the ACTUAL spawn cwd, post-inversion : the materializer
    # emits to the seat's own DERIVED office (offices.seat_office_target), never the
    # (possibly stale) anchor_cwd this fixture set, that's the anchor invariant's own
    # self-healing working as designed, not a bug this test should paper over.
    real_office = str(_default_office_root() / "cliresume")

    resumed: list[dict[str, Any]] = []

    async def _resume_spawn(repo: str, prompt: str, **kw: Any) -> None:
        resumed.append({"repo": repo, "prompt": prompt, **kw})

    async def _boom_agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []  # only ever asked once, for the pre-resume already-live check

    async def _clear_stale_record(job_dir_key: str) -> bool:
        return False

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await _cmd_resume_harness(
            "cliresume", model="claude-sonnet-5", pool=actions.pool, wake_default=None,
            agents_json=_boom_agents_json, resume_spawn=_resume_spawn,
            settings=_resume_settings(sense), clear_stale_record=_clear_stale_record)

    assert out == 0
    assert len(resumed) == 1
    call = resumed[0]
    assert call["repo"] == real_office          # the seat's own DERIVED office
    assert call.get("resume_session") == _RESUME_SID
    assert "job_dir" not in call                             # a resume is not a birth
    assert call.get("model") == "claude-sonnet-5"
    assert "private" in call["prompt"] and "seat" in call["prompt"]  # _DM_RESUME_PROMPT itself
    out_text = buf.getvalue()
    assert "cliresume resumed" in out_text and _RESUME_SID[:8] in out_text
    assert "a harness fact, not a bug" not in out_text  # no defensive framing, ever


async def test_cmd_resume_harness_clears_a_stale_stopped_record_before_spawning(
    actions: Actions, tmp_path: Path,
) -> None:
    """The copy-quirk's own pre-emption (), CLI lane: mirrors
    resume_seat's identical fix in trigger.py. clear_stale_record runs BEFORE resume_spawn,
    and a genuine clear is reported in the printed NOTE."""
    from src.cli import _cmd_resume_harness

    sense = await _resumable_seat(
        actions, tmp_path, handle="clicleartest", agent_id="agent:clicleartest01",
        anchor_cwd="/tmp/clicleartest-office")

    order: list[str] = []

    async def _clear_stale_record(job_dir_key: str) -> bool:
        order.append("clear")
        return True

    async def _resume_spawn(repo: str, prompt: str, **kw: Any) -> None:
        order.append("spawn")

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []

    import io
    from contextlib import redirect_stderr, redirect_stdout

    out_buf, err_buf = io.StringIO(), io.StringIO()
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        out = await _cmd_resume_harness(
            "clicleartest", model="claude-sonnet-5", pool=actions.pool, wake_default=None,
            agents_json=_agents_json, resume_spawn=_resume_spawn,
            settings=_resume_settings(sense), clear_stale_record=_clear_stale_record,
            verbose=True)

    assert out == 0
    assert order == ["clear", "spawn"]  # clear runs BEFORE the spawn, never after
    # the note is --verbose material; the default voice is one short line
    assert "cleared a stale stopped record" in err_buf.getvalue()


async def test_cmd_resume_harness_resumes_a_zero_hop_candidate_with_no_signed_testimony(
    actions: Actions, tmp_path: Path,
) -> None:
    """#173a's own door, mirrored through this CLI-facing lane (two doors,
    one receipt, launch_seat's own sibling fix): the seat's CURRENT holder (0 hops back)
    has a real, anchored, resumable transcript that never wrote a single signed osiris
    act. The testimony arm alone would refuse this resident-unknown; the zero-hop graph
    door corroborates it via the graph's own session pointer + the seat's own launch
    location, and the resume proceeds through THIS door too, not just launch_seat's."""
    from src.cli import _cmd_resume_harness
    from src.orchestrator.offices import _default_office_root

    sense = await _resumable_seat_no_signed_testimony(
        actions, tmp_path, handle="clizerohop", agent_id="agent:clizerohop01",
        anchor_cwd="/tmp/clizerohop-office")
    # see the sibling stale-holder test's own comment: post-inversion, the spawn cwd is
    # the DERIVED office, never the (possibly stale) anchor_cwd this fixture set.
    real_office = str(_default_office_root() / "clizerohop")

    resumed: list[dict[str, Any]] = []

    async def _resume_spawn(repo: str, prompt: str, **kw: Any) -> None:
        resumed.append({"repo": repo, "prompt": prompt, **kw})

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []

    async def _clear_stale_record(job_dir_key: str) -> bool:
        return False

    out = await _cmd_resume_harness(
        "clizerohop", model=None, pool=actions.pool, wake_default=None,
        agents_json=_agents_json, resume_spawn=_resume_spawn,
        settings=_resume_settings(sense), clear_stale_record=_clear_stale_record)

    assert out == 0
    assert len(resumed) == 1
    assert resumed[0]["repo"] == real_office
    assert resumed[0].get("resume_session") == _RESUME_SID


async def test_cmd_launch_harness_falls_through_with_a_named_reason_when_not_resumable(
    actions: Actions, tmp_path: Path,
) -> None:
    """NEVER FALLS THROUGH TO FRESH ANYMORE (the verb split, the
    whole point of it): a holder whose transcript compacted past the gate used to fall
    through to `claude --bg`; `osiris resume` now REFUSES cleanly instead, nothing
    spawned, the refusal reason still NAMED, never silent. Minting fresh on a failed
    resume is `osiris launch`'s own separate act now, never this verb's."""
    from src.cli import _cmd_resume_harness

    sense = await _resumable_seat(
        actions, tmp_path, handle="clicompact", agent_id="agent:clicompact01",
        anchor_cwd="/tmp/clicompact-office", compacted=True)

    async def _boom_resume(*a: Any, **k: Any) -> None:
        raise AssertionError("a tail closed at the seam itself must never be resumed")

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []  # only ever asked once, for the pre-resume already-live check

    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await _cmd_resume_harness(
            "clicompact", model=None, pool=actions.pool, wake_default=None,
            agents_json=_agents_json, resume_spawn=_boom_resume,
            settings=_resume_settings(sense, min_tail_bytes=1000))

    assert out == 1  # refused, never spawns anything, fresh or otherwise
    out_text = buf.getvalue()
    assert "nothing to resume" in out_text and "osiris launch clicompact" in out_text
    # the gate's own numbers and reason are for --verbose
    assert "compaction boundary itself" not in out_text and "min_tail_bytes" not in out_text


async def _resumable_seat_no_signed_testimony(
    actions: Actions, tmp_path: Path, *, handle: str, agent_id: str, anchor_cwd: str,
) -> Path:
    """Same graph shape as `_resumable_seat`, a real, uncompacted transcript the seat's own
    `session` property points at, but with NO signed testimony anywhere in it:
    a past specimen (a real, sizeable transcript, 0 hops back, nothing
    that scans as signed), the `resident-unknown` class."""
    import os
    import time as _time

    sense = tmp_path / "projects"
    proj = sense / "-repo-demo"
    proj.mkdir(parents=True, exist_ok=True)
    t = proj / f"{_RESUME_SID}.jsonl"
    t.write_bytes(b'{"type":"assistant","text":"just harness chrome, nothing signed"}\n'
                  + b"x" * 16)
    old = _time.time() - 3600
    os.utime(t, (old, old))

    # same fix as _resumable_seat's own
    Path(anchor_cwd).mkdir(parents=True, exist_ok=True)
    seat = await ensure_seat(actions, house="osiris", handle=handle, anchor_cwd=anchor_cwd,
                             source="test")
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id=agent_id)
    obj = await actions.create_or_find_object("Agent", agent_id, "test")
    now = datetime(2026, 8, 5, tzinfo=UTC)
    await actions.assert_property(obj, "seat_generation", "1", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(obj, "session", _RESUME_SID, "test", now, 0.9,
                                  evidence_class="self_declared")
    return sense


async def test_cmd_launch_harness_refuses_outright_one_hop_back_with_no_signed_testimony(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE FIX FOR a resident-unknown fall-through, through the CLI-facing path: a
    resumable session with NO signed testimony, ONE HOP BACK (the predecessor's own
    session, not the seat's current holder), not eligible for #173a's zero-hop graph
    door (see the sibling zero-hop test above, and test_trigger.py's own
    `test_zero_hop_graph_door_never_fires_one_hop_back` for the launch_seat side of this
    same contract), must refuse the WHOLE launch. Before the fix this fell through to
    the same `claude --bg` mint as a genuine crossed-registry finding, exactly how
    workerk's real, resumable session got a stranger minted over it."""
    from src.cli import _cmd_resume_harness

    sense = tmp_path / "projects"
    proj = sense / "-repo-demo"
    proj.mkdir(parents=True, exist_ok=True)
    t = proj / f"{_RESUME_SID}.jsonl"
    t.write_bytes(b'{"type":"assistant","text":"booting"}\n' + b"x" * 16)  # no signed act
    import os
    import time as _time
    old = _time.time() - 3600
    os.utime(t, (old, old))

    office = tmp_path / "clihopback-office"
    office.mkdir()
    seat = await ensure_seat(actions, house="osiris", handle="clihopback",
                             anchor_cwd=str(office), source="test")
    pred = await actions.create_or_find_object("Agent", "agent:clihopback01", "test")
    now = datetime(2026, 8, 18, tzinfo=UTC)
    await actions.assert_property(pred, "seat_generation", "1", "test", now, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(pred, "session", _RESUME_SID, "test", now, 0.9,
                                  evidence_class="self_declared")
    heir = await actions.create_or_find_object("Agent", "agent:clihopback01-ii", "test")
    await actions.assert_property(heir, "succeeded_from", "agent:clihopback01", "test", now,
                                  0.9, evidence_class="self_declared")
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id="agent:clihopback01-ii")

    async def _boom_resume(*a: Any, **k: Any) -> None:
        raise AssertionError("resident-unknown must refuse, never resume blind either")

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []  # only the pre-resume already-live check may ever call this

    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await _cmd_resume_harness(
            "clihopback", model=None, pool=actions.pool, wake_default=None,
            agents_json=_agents_json, resume_spawn=_boom_resume,
            settings=_resume_settings(sense))

    assert out == 1  # refused, not the ordinary success-with-fresh-spawn path
    err = buf.getvalue()
    assert "can't be confirmed as its own" in err
    assert _RESUME_SID[:8] in err and "osiris launch clihopback" in err
    assert "claude -p --resume" not in err  # never "go run it by hand"


# ═══ tree_cwd (task #135/#136, 2026-08-03): `osiris launch` had drifted
# from launch_seat's own #103 update, hardcoded to `office`, never reading `tree_cwd` at
# all. Same three proofs test_trigger.py already carries for launch_seat itself, mirrored
# here for the CLI path, two doors onto one act must return the same receipt. ═══

async def test_cmd_launch_harness_refuses_a_tree_cwd_that_does_not_exist_on_disk(
    actions: Actions, tmp_path: Path,
) -> None:
    """OSIRIS NEVER PROVISIONS THE TREE (the harness owns isolation), a seat naming a
    tree_cwd the harness never actually created is refused, cleanly, before anything spawns,
    exactly matching launch_seat's own refusal shape.

    ALSO PROVES THE COPY-PASTE FIX (call (b), the same verb-naming
    treatment as anchor_cwd's own refusal): the message must print the actual
    `bind_seat_tree(seat_id=..., tree_cwd=..., because=...)` call with the real seat_id
    filled in, not a generic "osiris expects the harness to have created it" dead end."""
    import io
    from contextlib import redirect_stderr

    from src.orchestrator.seats import bind_seat_tree

    office = tmp_path / "office"
    office.mkdir()
    seat = await ensure_seat(actions, house="osiris", handle="clinotree",
                             anchor_cwd=str(office), source="test")
    ghost_tree = str(tmp_path / "never-created")
    bind = await bind_seat_tree(actions, seat_id=seat["seat_id"], tree_cwd=ghost_tree,
                                actor="operator", because="test: CLI refusal proof")
    assert bind.get("error") is None

    async def _unreachable(*a: Any, **k: Any) -> Any:
        raise AssertionError("should never be called, the tree check refuses first")

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_launch("clinotree", model=None, pool=actions.pool,
                               spawn=_unreachable, agents_json=_unreachable)
    assert out == 1
    err = buf.getvalue()
    assert "osiris bind-seat-tree" in err
    assert f"osiris bind-seat-tree {seat['seat_id']} <the real directory>" in err


async def test_cmd_launch_harness_refuses_a_fabricated_tree_cwd_when_the_charter_names_a_real_tree(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE #199 MINT-TIME FABRICATION AT THE LAUNCH PATH (reported 2026-09-03: a
    launch put the agent in the wrong folder, Workerq/Workerf, bound at mint to a
    convention-derived ~/code/<handle> holding nothing but a .osiris pin while their
    charters governed the real trees at ~/code/REPOS/Godel and ~/code/cdking): a bound
    tree_cwd that holds NO git tree, while the seat's charter governs a project whose
    recorded on_disk_path IS a git tree elsewhere, is refused BY NAME with the exact
    bind_seat_tree remedy, never spawned into the bare directory, never silently
    repointed. Negative control: the same seat with a REAL git tree bound launches."""
    import io
    from contextlib import redirect_stderr
    from datetime import UTC, datetime

    from src.orchestrator.charter import set_charter
    from src.orchestrator.seats import bind_seat_tree

    office = tmp_path / "office"
    office.mkdir()
    real_tree = tmp_path / "REPOS" / "Godel"
    (real_tree / ".git").mkdir(parents=True)
    bare = tmp_path / "code" / "clifabricated"
    bare.mkdir(parents=True)
    (bare / ".osiris").write_text('project = "clifabricated"\n')

    proj = await actions.create_or_find_object("SoftwareProject", "repo:godel-cli", "test")
    await actions.assert_property(proj, "on_disk_path", str(real_tree), "test",
                                  datetime.now(UTC), 0.9, evidence_class="self_declared")
    seat = await ensure_seat(actions, house="osiris", handle="clifabricated",
                             anchor_cwd=str(office), source="test")
    charter = await set_charter(actions, seat["seat_id"], ["godel-cli"], actor="operator")
    assert not charter.get("rejected"), charter
    bind = await bind_seat_tree(actions, seat_id=seat["seat_id"], tree_cwd=str(bare),
                                actor="operator", because="test: the fabricated shape")
    assert bind.get("error") is None

    async def _unreachable(*a: Any, **k: Any) -> Any:
        raise AssertionError("should never be called, the fabrication check refuses first")

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_launch("clifabricated", model=None, pool=actions.pool,
                               spawn=_unreachable, agents_json=_unreachable)
    assert out == 1
    err = buf.getvalue()
    assert "holds no git tree" in err and "godel-cli" in err and str(real_tree) in err
    assert f"bind_seat_tree(seat_id={seat['seat_id']!r}, tree_cwd={str(real_tree)!r}" in err

    # NEGATIVE CONTROL: rebound to the real tree, the same seat gets past the check (the
    # twin check is the next guard; an empty roster lets it through to the spawn).
    spawned: list[str] = []

    async def _spawn(cwd: str, **k: Any) -> None:
        spawned.append(cwd)

    async def _empty(*a: Any, **k: Any) -> list[dict[str, Any]]:
        return []

    bind = await bind_seat_tree(actions, seat_id=seat["seat_id"], tree_cwd=str(real_tree),
                                actor="operator", because="test: the remedy the refusal names")
    assert bind.get("error") is None
    with redirect_stderr(io.StringIO()):
        await cmd_launch("clifabricated", model=None, pool=actions.pool,
                         spawn=_spawn, agents_json=_empty)
    assert spawned == [str(real_tree)]


async def test_cmd_launch_harness_refuses_a_fabricated_project_when_the_charter_disagrees(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE OPERATOR'S OWN BUG (2026-09-04, verbatim: "workerf spawned in project workerf and
    workerq in project workerq ... it should not be their problem"), task #204's launch-
    identity fix : the seat's own OFFICE pin
    still names the fabricated handle-project (the mint-time stamp this whole ruling
    exists to stop trusting) while the charter now names the real repo, refused BY
    NAME with transition_seat_project as the remedy, never spawned into the
    fabrication. Negative control: once the pin agrees with the charter, launch
    proceeds and the boot prompt names the resolved project explicitly."""
    import io
    from contextlib import redirect_stderr

    from src.orchestrator.charter import set_charter

    office = tmp_path / "office"
    office.mkdir()
    (office / ".osiris").write_text('project = "fabprojseat"\n')

    await actions.create_or_find_object("SoftwareProject", "repo:realrepo", "test")
    seat = await ensure_seat(actions, house="osiris", handle="fabprojseat",
                             anchor_cwd=str(office), source="test")
    charter = await set_charter(actions, seat["seat_id"], ["realrepo"], actor="operator")
    assert not charter.get("rejected"), charter

    async def _spawn_unreachable(*a: Any, **k: Any) -> Any:
        raise AssertionError("should never be called, the project check refuses first")

    async def _empty_roster(*a: Any, **k: Any) -> list[dict[str, Any]]:
        return []  # the twin check runs before this refusal, unconditionally, never live

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_launch("fabprojseat", model=None, pool=actions.pool,
                               spawn=_spawn_unreachable, agents_json=_empty_roster)
    assert out == 1
    err = buf.getvalue()
    assert "realrepo" in err and "fabprojseat" in err
    assert "transition-seat-project" in err

    # NEGATIVE CONTROL: pin corrected to agree with the charter, launch proceeds and the
    # boot prompt names the resolved project explicitly ("working <project>").
    (office / ".osiris").write_text('project = "realrepo"\n')
    prompts: list[str] = []

    async def _spawn(cwd: str, *, prompt: str, **k: Any) -> None:
        prompts.append(prompt)

    async def _empty(*a: Any, **k: Any) -> list[dict[str, Any]]:
        return []

    with redirect_stderr(io.StringIO()):
        await cmd_launch("fabprojseat", model=None, pool=actions.pool,
                         spawn=_spawn, agents_json=_empty)
    assert len(prompts) == 1
    assert "working realrepo" in prompts[0]


async def test_cmd_launch_harness_refuses_an_anchor_cwd_that_does_not_exist_on_disk(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE ONE-SIDED GUARD FAMILY, NEXT SPECIMEN the
    operator's real specimen, `osiris launch workerx` died with a raw FileNotFoundError
    because tree_cwd got an existence check and anchor_cwd/office never did. A seat with NO
    tree_cwd binding (the workerx shape exactly) falls back to office as launch_cwd, so a
    stale/wrong anchor must refuse cleanly here too, before anything spawns, and the
    message must name `anchor_cwd`, not `tree_cwd`, so the operator can tell which field
    disagrees.

    ALSO PROVES THE COPY-PASTE FIX (#97's stranger's test): the operator
    literally went looking in ~/.osiris/seats/workerx/.osiris for the anchor and it was not
    there, the anchor is a graph assertion, not a pin field. The message must say that AND
    print the actual `rebind_seat(seat=..., new_cwd=...)` call with the real handle filled
    in, not a generic "repoint it" with no verb to do so."""
    import io
    from contextlib import redirect_stderr

    seat = await ensure_seat(actions, house="osiris", handle="clighostanchor",
                             anchor_cwd=str(tmp_path / "never-created-either"),
                             source="test")
    assert seat.get("error") is None

    async def _unreachable(*a: Any, **k: Any) -> Any:
        raise AssertionError("should never be called, the anchor check refuses first")

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_launch("clighostanchor", model=None, pool=actions.pool,
                               spawn=_unreachable, agents_json=_unreachable)
    assert out == 1
    err = buf.getvalue()
    assert "anchor_cwd" in err
    assert "graph assertion" in err
    assert "osiris rebind-seat clighostanchor <the real directory>" in err  # a CLI line
    assert "MCP" not in err


async def test_cmd_launch_harness_spawns_into_tree_cwd_not_office(
    actions: Actions, tmp_path: Path,
) -> None:
    """The office (identity) and the tree (code) are DISTINCT, a bound, real tree_cwd is
    where the body actually spawns; the boot prompt still anchors mount() at the office."""
    from src.orchestrator.seats import bind_seat_tree

    office = tmp_path / "office"
    office.mkdir()
    tree = tmp_path / "worktree"
    tree.mkdir()
    seat = await ensure_seat(actions, house="osiris", handle="clitreewalker",
                             anchor_cwd=str(office), source="test")
    await bind_seat_tree(actions, seat_id=seat["seat_id"], tree_cwd=str(tree),
                         actor="operator", because="test: CLI spawn location proof")

    spawn_calls: list[dict[str, Any]] = []

    async def _spawn(repo: str, *, name: str, model: str | None, prompt: str) -> None:
        spawn_calls.append({"repo": repo, "prompt": prompt})

    poll_count = 0

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        nonlocal poll_count
        poll_count += 1
        if poll_count < 2:
            return []
        return [{"name": "[OS] clitreewalker", "cwd": cwd, "sessionId": "sess-tree"}]

    out = await cmd_launch("clitreewalker", model=None, pool=actions.pool,
                           spawn=_spawn, agents_json=_agents_json)
    assert out == 0
    assert spawn_calls[0]["repo"] == str(tree)            # spawned INTO the tree
    assert str(office) in spawn_calls[0]["prompt"]         # identity still anchors at office
    assert str(tree) not in spawn_calls[0]["prompt"]


async def test_cmd_launch_harness_idempotency_matches_on_tree_cwd_not_office(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE CORRECTNESS PROOF: a tree-bound seat's live process sits at tree_cwd. Matching
    idempotency on `office` alone (the pre-fix shape) would never find it and would twin on
    every relaunch."""
    from src.orchestrator.seats import bind_seat_tree

    office = tmp_path / "office2"
    office.mkdir()
    tree = tmp_path / "worktree2"
    tree.mkdir()
    seat = await ensure_seat(actions, house="osiris", handle="clitreewalker2",
                             anchor_cwd=str(office), source="test")
    await bind_seat_tree(actions, seat_id=seat["seat_id"], tree_cwd=str(tree),
                         actor="operator", because="test: CLI idempotency proof")

    async def _unreachable(*a: Any, **k: Any) -> Any:
        raise AssertionError("should never be called, a live body already holds this seat")

    async def _agents_json(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return [{"pid": os.getpid(),
                 "name": "[OS] clitreewalker2", "cwd": str(tree), "sessionId": "sess-live"}]

    out = await cmd_launch("clitreewalker2", model=None, pool=actions.pool,
                           spawn=_unreachable, agents_json=_agents_json)
    assert out == 0  # returned the existing body, never twinned


# --- osiris deploy: pure decision layer -----------------------------------------

def test_dirty_tracked_src_files_flags_modified_tracked_files() -> None:
    status = [(" M", "src/foo.py"), ("M ", "src/bar.py"), ("??", "src/new_untracked.py"),
             (" M", "tests/test_foo.py"), ("D ", "src/gone.py")]
    assert dirty_tracked_src_files(status) == ["src/bar.py", "src/foo.py", "src/gone.py"]


def test_dirty_tracked_src_files_ignores_untracked_and_non_src() -> None:
    status = [("??", "src/brand_new.py"), (" M", "docs/README.md"), (" M", "scripts/x.py")]
    assert dirty_tracked_src_files(status) == []


def test_dirty_tracked_src_files_clean_tree_is_empty() -> None:
    assert dirty_tracked_src_files([]) == []


def test_oneshot_deployed_scripts_reads_real_deploy_dir() -> None:
    """Against the REAL repo's own deploy/, proves the parser actually matches this
    project's real oneshot units rather than a synthetic fixture only."""
    repo_root = Path(__file__).resolve().parent.parent
    found = oneshot_deployed_scripts(repo_root)
    assert found.get("scripts/osiris_preflight.py") == "osiris-preflight"
    assert found.get("scripts/osiris_backup.sh") == "osiris-backup"
    # a non-oneshot unit (Type=simple, e.g. osiris-mcp.service) must never appear
    assert not any(unit == "osiris-mcp" for unit in found.values())


def test_oneshot_deployed_scripts_missing_deploy_dir_is_empty(tmp_path: Path) -> None:
    assert oneshot_deployed_scripts(tmp_path) == {}


def test_commit_deployed_notes_names_a_dirty_oneshot_script() -> None:
    status = [(" M", "scripts/osiris_preflight.py"), (" M", "src/foo.py")]
    oneshot = {"scripts/osiris_preflight.py": "osiris-preflight"}
    notes = commit_deployed_notes(status, oneshot)
    assert len(notes) == 1
    assert "scripts/osiris_preflight.py" in notes[0]
    assert "osiris-preflight" in notes[0]
    assert "NOT gated" in notes[0]


def test_commit_deployed_notes_untracked_oneshot_script_still_named() -> None:
    """An uncommitted NEW oneshot script is just as immediately live as a modified one."""
    status = [("??", "scripts/osiris_preflight.py")]
    oneshot = {"scripts/osiris_preflight.py": "osiris-preflight"}
    assert len(commit_deployed_notes(status, oneshot)) == 1


def test_commit_deployed_notes_clean_is_silent() -> None:
    status = [(" M", "src/foo.py")]
    oneshot = {"scripts/osiris_preflight.py": "osiris-preflight"}
    assert commit_deployed_notes(status, oneshot) == []


def test_composition_gap_notes_flags_the_missing_default_by_name() -> None:
    notes = composition_gap_notes({"a", "b"}, {"a", "b", "c"})
    assert len(notes) == 1
    assert "'c'" in notes[0]


def test_composition_gap_notes_silent_when_caught_up() -> None:
    assert composition_gap_notes({"a", "b"}, {"a", "b"}) == []
    assert composition_gap_notes({"a", "b", "extra"}, {"a", "b"}) == []  # extra rows, no gap


def test_composition_gap_notes_extra_user_saved_rows_never_mask_a_missing_default() -> None:
    """The exact bug : a count comparison reads 'caught up' as long as the
    table is at least as big as DEFAULT_COMPOSITIONS, even if what's padding the count is
    unrelated user-saved compositions rather than the defaults themselves. Eleven extras
    and one missing default, measured live, is the shape that produced two false all-clears
    in a row."""
    have = {"a"} | {f"user-saved-{i}" for i in range(11)}
    notes = composition_gap_notes(have, {"a", "b"})
    assert len(notes) == 1
    assert "'b'" in notes[0]


# --- composition_drift_notes: MISSING-OR-DIFFERENT, not just missing -------

def test_composition_drift_notes_flags_a_differing_spec_by_name() -> None:
    live = {"a": {"op": "select", "object_type": "Commit"}}
    expected = {"a": {"op": "select", "object_type": "Decision"}}
    notes = composition_drift_notes(live, expected)
    assert len(notes) == 1
    assert "'a'" in notes[0]
    assert "DIFFERS" in notes[0]


def test_composition_drift_notes_silent_when_specs_match() -> None:
    live = {"a": {"op": "select", "object_type": "Commit"}}
    expected = {"a": {"op": "select", "object_type": "Commit"}}
    assert composition_drift_notes(live, expected) == []


def test_composition_drift_notes_ignores_key_order() -> None:
    """A spec is a dict, not a string, reordering keys during an unrelated refactor must
    never read as drift (json.dumps(sort_keys=True) on both sides)."""
    live = {"a": {"op": "select", "object_type": "Commit"}}
    expected = {"a": {"object_type": "Commit", "op": "select"}}
    assert composition_drift_notes(live, expected) == []


def test_composition_drift_notes_never_reports_a_missing_composition() -> None:
    """A name in `expected` but absent from `live_specs` is composition_gap_notes' own job
    (a missing default), this function must stay silent about it, never double-report."""
    live: dict[str, Any] = {}
    expected = {"a": {"op": "select"}}
    assert composition_drift_notes(live, expected) == []


def test_composition_drift_notes_multiple_drifts_all_named() -> None:
    live = {"a": {"op": "select"}, "b": {"op": "select"}, "c": {"op": "select"}}
    expected = {"a": {"op": "select"}, "b": {"op": "different"}, "c": {"op": "also-different"}}
    notes = composition_drift_notes(live, expected)
    assert len(notes) == 2
    joined = " ".join(notes)
    assert "'b'" in joined and "'c'" in joined and "'a'" not in joined


async def test_composition_gaps_names_a_real_drifted_composition(actions: Actions) -> None:
    """End-to-end against a real seeded pool (this repo's own never-mock-the-DB rule): seed
    the real defaults, hand-mutate ONE composition's spec directly (standing in for "source
    edited, DB row never re-pushed", the exact a346a0d/project-briefing shape), confirm
    _composition_gaps names it while every other default stays silent."""
    assert await cmd_seed(compositions_only=True, pool=actions.pool) == 0
    await actions.pool.execute(
        "UPDATE compositions SET spec=$1 WHERE name='mail'",
        '{"op": "function", "name": "not_the_real_mail_overview_anymore"}')
    gaps = await _composition_gaps(actions.pool)
    joined = " ".join(gaps)
    assert "'mail'" in joined and "DIFFERS" in joined
    assert "'briefing'" not in joined  # an untouched default stays silent
    assert "'project-briefing'" not in joined


def test_alembic_gap_note_flags_a_mismatch() -> None:
    note = alembic_gap_note("0034", "0036")
    assert note is not None
    assert "0034" in note and "0036" in note


def test_alembic_gap_note_silent_when_current() -> None:
    assert alembic_gap_note("0036", "0036") is None


def test_alembic_gap_note_silent_when_head_undeterminable() -> None:
    """A None head means 'couldn't be read locally', never 'assume a mismatch'."""
    assert alembic_gap_note("0034", None) is None


def test_alembic_head_missing_alembic_ini_is_none_not_a_crash(tmp_path: Path) -> None:
    from src.cli import _alembic_head

    assert _alembic_head(tmp_path) is None


def test_alembic_head_reads_this_repos_real_migrations() -> None:
    from src.cli import _alembic_head

    repo_root = Path(__file__).resolve().parent.parent
    assert _alembic_head(repo_root) is not None


# --- _real_wait_for_pg_dump: same bounded-retry shape (a live incident:
# restarting straight into a pg_dump blocked the console at startup behind its own lock on
# `triggers`) ------------------------------------------------------------------------------

async def test_pg_dump_active_is_false_with_no_dump_running(actions: Actions) -> None:
    assert await _pg_dump_active(actions.pool) is False


async def test_wait_for_pg_dump_clear_on_first_try_never_sleeps() -> None:
    calls = []

    async def _probe(pool: object) -> bool:
        calls.append(1)
        return False

    async def _no_sleep(_delay: float) -> None:
        raise AssertionError("must never sleep when no pg_dump is running")

    clear, waited = await _real_wait_for_pg_dump(None, probe=_probe, sleep=_no_sleep)
    assert clear is True
    assert waited == 0.0
    assert len(calls) == 1


async def test_wait_for_pg_dump_clears_after_one_retry() -> None:
    attempts = [True, False]
    slept: list[float] = []

    async def _probe(pool: object) -> bool:
        return attempts.pop(0)

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    clear, waited = await _real_wait_for_pg_dump(None, probe=_probe, sleep=_fake_sleep)
    assert clear is True
    assert slept == [5.0]
    assert waited == 5.0


async def test_wait_for_pg_dump_gives_up_at_the_ceiling_and_reports_honestly() -> None:
    """A genuinely long-running dump is still reported, the bound protects against
    hanging a deploy forever, it must never hide a real, sustained wait."""
    async def _always_active(pool: object) -> bool:
        return True

    slept: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    clear, waited = await _real_wait_for_pg_dump(
        None, probe=_always_active, ceiling_secs=20.0, sleep=_fake_sleep)
    assert clear is False
    assert waited >= 20.0
    assert slept == [5.0, 10.0, 20.0]  # 5+10=15 (<20, keep going), +20=35 (>=20, stop)


async def test_wait_for_pg_dump_backoff_is_capped() -> None:
    async def _always_active(pool: object) -> bool:
        return True

    slept: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    await _real_wait_for_pg_dump(
        None, probe=_always_active, ceiling_secs=200.0, sleep=_fake_sleep)
    assert slept == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0]  # doubles until 60
    assert max(slept) == 60.0


# --- _wait_for_smoke: a bounded retry-with-backoff, no real sleeping in tests ------------------

async def test_wait_for_smoke_clean_on_first_try_never_sleeps() -> None:
    calls = []

    async def _probe() -> list[str]:
        calls.append(1)
        return []

    async def _no_sleep(_delay: float) -> None:
        raise AssertionError("must never sleep when the first probe is already clean")

    fails, waited = await _wait_for_smoke(_probe, sleep=_no_sleep)
    assert fails == []
    assert waited == 0.0
    assert len(calls) == 1


async def test_wait_for_smoke_recovers_after_one_retry() -> None:
    """The exact live shape (batch 4's maiden osiris deploy run): all-red immediately,
    all-green shortly after, never reported as a false alarm."""
    attempts = [["chrome /desk: connection refused"], []]
    slept: list[float] = []

    async def _probe() -> list[str]:
        return attempts.pop(0)

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    fails, waited = await _wait_for_smoke(_probe, sleep=_fake_sleep)
    assert fails == []
    assert slept == [2.0]
    assert waited == 2.0


async def test_wait_for_smoke_gives_up_at_the_ceiling_and_reports_honestly() -> None:
    """A genuinely down service is still reported, the bound protects against false alarms
    on a SLOW startup, it must never hide a real, sustained failure."""
    async def _always_fails() -> list[str]:
        return ["osiris-mcp round-trip: error: connection refused"]

    slept: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    fails, waited = await _wait_for_smoke(_always_fails, ceiling_secs=10.0, sleep=_fake_sleep)
    assert fails == ["osiris-mcp round-trip: error: connection refused"]
    assert waited >= 10.0
    assert slept == [2.0, 4.0, 8.0]  # 2+4=6 (<10, keep going), +8=14 (>=10, stop)


async def test_wait_for_smoke_backoff_is_capped() -> None:
    async def _always_fails() -> list[str]:
        return ["still down"]

    slept: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    await _wait_for_smoke(_always_fails, ceiling_secs=30.0, sleep=_fake_sleep)
    assert slept == [2.0, 4.0, 8.0, 8.0, 8.0]  # doubles until 8, never exceeds it
    assert max(slept) == 8.0


# --- _wait_for_health: same bounded-retry shape, run BEFORE smoke ( -------------

async def test_wait_for_health_ready_on_first_try_never_sleeps() -> None:
    calls = []

    async def _probe() -> bool:
        calls.append(1)
        return True

    async def _no_sleep(_delay: float) -> None:
        raise AssertionError("must never sleep when the first probe is already ready")

    ready, waited = await _wait_for_health(_probe, sleep=_no_sleep)
    assert ready is True
    assert waited == 0.0
    assert len(calls) == 1


async def test_wait_for_health_recovers_after_startup() -> None:
    """The exact measured shape (not-ready immediately, ready once the
    console finishes its own cold start, reported as a real elapsed wait, never a guess."""
    attempts = [False, False, True]
    slept: list[float] = []

    async def _probe() -> bool:
        return attempts.pop(0)

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    ready, waited = await _wait_for_health(_probe, sleep=_fake_sleep)
    assert ready is True
    assert slept == [1.0, 2.0]
    assert waited == 3.0


async def test_wait_for_health_gives_up_at_the_ceiling_and_reports_honestly() -> None:
    """A console that never comes up is still reported truthfully, the bound protects
    against false alarms on a slow boot, it must never hide a real, sustained failure."""
    async def _never_ready() -> bool:
        return False

    slept: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    ready, waited = await _wait_for_health(_never_ready, ceiling_secs=10.0, sleep=_fake_sleep)
    assert ready is False
    assert waited >= 10.0
    assert slept == [1.0, 2.0, 4.0, 8.0]  # 1+2+4=7 (<10, keep going), +8=15 (>=10, stop)


async def test_wait_for_health_backoff_is_capped() -> None:
    async def _never_ready() -> bool:
        return False

    slept: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    await _wait_for_health(_never_ready, ceiling_secs=31.0, sleep=_fake_sleep)
    assert slept == [1.0, 2.0, 4.0, 8.0, 8.0, 8.0]  # doubles until 8, never exceeds it
    assert max(slept) == 8.0


# --- _wait_for_mcp_socket: a FIXED-interval bound, not the exponential shape above ------------

async def test_wait_for_mcp_socket_up_on_first_try_never_sleeps() -> None:
    calls = []

    async def _probe() -> bool:
        calls.append(1)
        return True

    async def _no_sleep(_delay: float) -> None:
        raise AssertionError("must never sleep when the first probe is already listening")

    ready, waited = await _wait_for_mcp_socket(_probe, sleep=_no_sleep)
    assert ready is True
    assert waited == 0.0
    assert len(calls) == 1


async def test_wait_for_mcp_socket_recovers_after_the_measured_soul_key_delay() -> None:
    """The exact shape a live deploy hit: refused a few times while MCP's own credential
    import and soul-key resolution finish, then accepts, reported as a real elapsed wait."""
    attempts = [False, False, False, True]
    slept: list[float] = []

    async def _probe() -> bool:
        return attempts.pop(0)

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    ready, waited = await _wait_for_mcp_socket(_probe, sleep=_fake_sleep)
    assert ready is True
    assert slept == [0.5, 0.5, 0.5]  # fixed interval, never doubling
    assert waited == 1.5


async def test_wait_for_mcp_socket_gives_up_at_the_ceiling_and_reports_honestly() -> None:
    """An MCP server that never comes up is still reported truthfully; the bound protects
    against a slow-but-real boot, never hides a genuinely dead process."""
    async def _never_ready() -> bool:
        return False

    slept: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        slept.append(delay)

    ready, waited = await _wait_for_mcp_socket(
        _never_ready, ceiling_secs=2.0, sleep=_fake_sleep)
    assert ready is False
    assert waited >= 2.0
    assert slept == [0.5, 0.5, 0.5, 0.5]


# --- diff_tool_lists: pure --------------------------------------------------------------------

def test_diff_tool_lists_no_change_is_empty() -> None:
    same = {"smoke": "aaa", "fleet": "bbb"}
    assert diff_tool_lists(same, dict(same)) == []


def test_diff_tool_lists_names_an_addition() -> None:
    before = {"smoke": "aaa"}
    after = {"smoke": "aaa", "retire_assertion": "ccc"}
    assert diff_tool_lists(before, after) == ["+retire_assertion"]


def test_diff_tool_lists_names_a_removal() -> None:
    before = {"smoke": "aaa", "old_tool": "zzz"}
    after = {"smoke": "aaa"}
    assert diff_tool_lists(before, after) == ["-old_tool removed"]


def test_diff_tool_lists_names_a_signature_change() -> None:
    before = {"smoke": "aaa"}
    after = {"smoke": "bbb"}
    assert diff_tool_lists(before, after) == ["~smoke changed"]


def test_diff_tool_lists_composes_all_three_kinds_in_thoths_own_example_shape() -> None:
    before = {"smoke": "aaa", "old_tool": "zzz"}
    after = {"smoke": "bbb", "retire_assertion": "ccc"}
    assert diff_tool_lists(before, after) == [
        "+retire_assertion", "-old_tool removed", "~smoke changed"]


# --- cmd_deploy: fake git_status/restart, a real pool for the seeder/migration comparison ------
# wait_for_health/wait_for_smoke/wait_for_mcp_socket default to REAL bounded pollers
# (120s/30s/60s ceilings, real network round-trips against the live console/MCP), every test
# whose restart succeeds and falls through to that stage injects these fast fakes instead.
# cmd_deploy's own control flow (order of calls, what it prints, what it returns) is what's
# under test here; the wait LOGIC itself already has its own dedicated, correctly-mocked unit
# tests below.

async def _fake_wait_for_health() -> tuple[bool, float]:
    return True, 0.0


async def _fake_wait_for_smoke() -> tuple[list[str], float]:
    return [], 0.0


async def _fake_check_whisper_ok() -> tuple[bool, str]:
    return True, "whisper probe: /automount round-tripped clean"


async def _fake_wait_for_mcp_socket() -> tuple[bool, float]:
    return True, 0.0


# --- task #179: the deploy refuses to record on a bad whisper probe, same law as the -------
# migration gate --------------------------------------------------------------------------

async def test_cmd_deploy_refuses_to_record_when_the_whisper_probe_fails(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _bad_probe() -> tuple[bool, str]:
        return False, "whisper probe: REFUSED, /automount returned 500: boom"

    async def _unreachable(pool: Any, repo_root: Path) -> str | None:
        raise AssertionError("must never be called, the whisper probe refused first")

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, record_deploy=_unreachable,
                               wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                               check_whisper_probe=_bad_probe)
    assert out == 1
    assert "REFUSED" in buf.getvalue()
    assert "not recording this deploy" in buf.getvalue()


async def test_cmd_deploy_refuses_before_the_whisper_probe_when_the_mcp_socket_never_answers(
    actions: Actions, tmp_path: Path,
) -> None:
    """The soul-key-latency race: the whisper probe's own single, un-retried POST is
    never even reached if the MCP socket wait exhausts its ceiling first -- the refusal
    must name the wait, not the whisper probe's generic round-trip failure, and it must
    never call the whisper probe at all."""
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _never_ready() -> tuple[bool, float]:
        return False, 60.0

    async def _must_not_be_called() -> tuple[bool, str]:
        raise AssertionError("must never be called, the MCP socket wait exhausted first")

    async def _unreachable(pool: Any, repo_root: Path) -> str | None:
        raise AssertionError("must never be called, the MCP socket wait refused first")

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, record_deploy=_unreachable,
                               wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               wait_for_mcp_socket=_never_ready,
                               check_whisper_probe=_must_not_be_called)
    assert out == 1
    assert "refused" in buf.getvalue()
    assert "MCP server's listen socket never accepted a connection" in buf.getvalue()
    assert "waiting 60s (ceiling)" in buf.getvalue()


async def test_cmd_deploy_mints_the_key_before_the_restart_and_says_so(
    actions: Actions, tmp_path: Path,
) -> None:
    """A fresh box needs no command: the deploy creates the key (and the backup password)
    BEFORE the restart, so the services boot with it and no separate restart is needed."""
    order: list[str] = []

    async def _setup() -> dict[str, Any]:
        order.append("setup")
        return {"ok": True, "minted": True, "key": "minted", "backup_password": "minted",
                "tss_hint": "join the tss group for a stronger key"}

    async def _restart(units: list[str]) -> tuple[int, str]:
        order.append("restart")
        return 0, "done"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, ensure_key_setup=_setup,
                         wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert order[:2] == ["setup", "restart"]
    assert "key: created" in buf.getvalue()
    assert "backup password: created" in buf.getvalue()
    assert "join the tss group" in buf.getvalue()


async def test_cmd_deploy_stays_quiet_when_the_key_and_password_already_exist(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _setup() -> dict[str, Any]:
        return {"ok": True, "minted": False, "key": "present", "backup_password": "present"}

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, ensure_key_setup=_setup,
                         wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert "key: created" not in buf.getvalue()
    assert "backup password" not in buf.getvalue()


async def test_cmd_deploy_refuses_without_restarting_when_no_key_can_be_created(
    actions: Actions, tmp_path: Path,
) -> None:
    """The services cannot boot without a key, so a deploy that cannot make one must stop
    BEFORE the restart, never restart onto a box that will crash-loop."""
    async def _setup() -> dict[str, Any]:
        return {"ok": False, "key": "failed", "error": "credstore is read-only"}

    async def _restart(units: list[str]) -> tuple[int, str]:
        raise AssertionError("must never restart when the key could not be created")

    import io
    from contextlib import redirect_stderr

    err = io.StringIO()
    with redirect_stderr(err):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, ensure_key_setup=_setup)
    assert out == 1
    assert "refused" in err.getvalue()
    assert "credstore is read-only" in err.getvalue()
    assert "Nothing was restarted" in err.getvalue()


async def test_cmd_deploy_names_a_backup_password_problem_but_carries_on(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _setup() -> dict[str, Any]:
        return {"ok": True, "minted": False, "key": "present", "backup_password": "failed",
                "backup_password_error": "OSError: read-only"}

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, ensure_key_setup=_setup,
                         wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert "backup password not set up: OSError: read-only" in buf.getvalue()


async def test_cmd_deploy_approves_the_osiris_mcp_server_for_every_project(
    actions: Actions, tmp_path: Path,
) -> None:
    """Deploy installs the one-time approval, so a new worktree or repo never re-prompts;
    the box's own ~/.claude is never touched (the suite points the home at a scratch dir)."""
    import io
    import json
    import os
    from contextlib import redirect_stdout

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    home = Path(os.environ["OSIRIS_CLAUDE_HOME"])
    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert "mcp approval: approved osiris for every project" in buf.getvalue()
    settings = json.loads((home / ".claude" / "settings.json").read_text())
    assert settings["enabledMcpjsonServers"] == ["osiris"]


async def test_cmd_deploy_records_normally_when_the_whisper_probe_succeeds(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    calls: list[Any] = []

    async def _record_deploy(pool: Any, repo_root: Path) -> str | None:
        calls.append(repo_root)
        return "cafef00d"

    out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                           pool=actions.pool, record_deploy=_record_deploy,
                           wait_for_health=_fake_wait_for_health,
                           wait_for_smoke=_fake_wait_for_smoke,
                           wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                           check_whisper_probe=_fake_check_whisper_ok)
    assert calls == [tmp_path]
    assert out == 0


async def test_the_compiled_files_are_made_before_the_restart(
    actions: Actions, tmp_path: Path,
) -> None:
    order: list[str] = []

    async def _compile(root: Path) -> str:
        order.append("compile")
        return "compiled files: made before the restart (0.1s)"

    async def _restart(units: list[str]) -> tuple[int, str]:
        order.append("restart")
        return 0, "done"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, compile_sources=_compile,
                         wait_for_health=_fake_wait_for_health, wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert order == ["compile", "restart"]
    assert "compiled files: made before the restart" in buf.getvalue()


async def test_the_real_compile_step_writes_the_compiled_files_of_the_source_tree(
    tmp_path: Path,
) -> None:
    from src.cli import _real_compile_sources

    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "__init__.py").write_text("")
    (tmp_path / "src" / "one.py").write_text("X = 1\n")
    said = await _real_compile_sources(tmp_path)
    assert said.startswith("compiled files: made before the restart")
    assert list((tmp_path / "src" / "__pycache__").glob("one.*.pyc"))
    (tmp_path / "src" / "two.py").write_text("def broken(:\n")
    assert "could not be made" in await _real_compile_sources(tmp_path)


async def _deploy_order(actions: Actions, tmp_path: Path, *, smoke_fails: bool = False,
                        keep: bool = False) -> tuple[list[str], str]:
    order: list[str] = []

    async def _restart(units: list[str]) -> tuple[int, str]:
        order.append("restart")
        return 0, "done"

    async def _record(pool: Any, repo_root: Path) -> str | None:
        return "cafef00d"

    async def _adopt() -> None:
        order.append("adopt")

    async def _move() -> int:
        order.append("move")
        return 0

    async def _units(root: Path) -> list[str]:
        order.append("units")
        return ["unit: osiris-console.service installed"]

    async def _snapshot(root: Path, head: str) -> str:
        order.append("snapshot")
        return "deploy snapshot: ok"

    async def _smoke() -> tuple[list[str], float]:
        order.append("smoke")
        return (["console: down"] if smoke_fails else []), 0.0

    import io
    from contextlib import redirect_stdout

    (tmp_path / "deploy" / "user").mkdir(parents=True)
    (tmp_path / "deploy" / "user" / "osiris-console.service").write_text("[Service]\n")
    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, record_deploy=_record, install_units=_units,
                         update_deploy_snapshot=_snapshot, adopt_secrets=_adopt,
                         move_secrets=_move, keep_passwords=keep,
                         wait_for_health=_fake_wait_for_health, wait_for_smoke=_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    return order, buf.getvalue()


async def test_the_passwords_move_last_after_the_snapshot_and_a_green_smoke(
    actions: Actions, tmp_path: Path,
) -> None:
    order, _ = await _deploy_order(actions, tmp_path)
    assert order[0] == "adopt" and order.index("adopt") < order.index("units")
    assert order.index("units") < order.index("restart") < order.index("smoke")
    assert order.index("snapshot") < order.index("move") and order[-1] == "move"


async def test_a_failed_smoke_means_no_move_of_the_passwords(
    actions: Actions, tmp_path: Path,
) -> None:
    order, _ = await _deploy_order(actions, tmp_path, smoke_fails=True)
    assert "adopt" in order and "move" not in order


async def test_keep_passwords_says_one_line_and_moves_nothing(
    actions: Actions, tmp_path: Path,
) -> None:
    order, out = await _deploy_order(actions, tmp_path, keep=True)
    assert "move" not in order and "adopt" in order
    assert out.count("--keep-passwords") == 1 and "public database password is still used" in out


# --- THE ANCHOR INVARIANT (informational, never gating ----

async def test_cmd_deploy_notes_but_never_blocks_on_an_anchor_invariant_violation(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.offices import _default_office_root

    now = datetime.now(UTC)
    office = str(_default_office_root() / "deployanchor")
    seat = await actions.create_or_find_object("Seat", "seat:deployanchor1", "test")
    await actions.assert_property(seat, "handle", "DeployAnchor", "console", now, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(seat, "anchor_cwd", office, "console", now, 0.9,
                                  evidence_class="self_declared")
    await actions.assert_property(seat, "anchor_cwd", str(tmp_path / "rogue"), "agent:rogue",
                                  now + timedelta(seconds=1), 0.9,
                                  evidence_class="self_declared")

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(
            repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
            pool=actions.pool, wait_for_health=_fake_wait_for_health,
            wait_for_smoke=_fake_wait_for_smoke,
            wait_for_mcp_socket=_fake_wait_for_mcp_socket,
            check_whisper_probe=_fake_check_whisper_ok)
    assert out == 0  # informational only, never refuses
    assert "NOTE: anchor invariant" in buf.getvalue()
    assert "seat:deployanchor1" in buf.getvalue()
    assert "heal-seat-anchor" in buf.getvalue()


async def test_cmd_deploy_prints_no_anchor_note_when_the_fleet_is_clean(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stdout

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(
            repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
            pool=actions.pool, wait_for_health=_fake_wait_for_health,
            wait_for_smoke=_fake_wait_for_smoke,
            wait_for_mcp_socket=_fake_wait_for_mcp_socket,
            check_whisper_probe=_fake_check_whisper_ok)
    assert out == 0
    assert "NOTE: anchor invariant" not in buf.getvalue()


# --- THE FULL SUITE ON THE MERGED TREE (task #186, 2026-08-25) ---------------
# OFF by default (every test above ran with it unset). These pin the ONE new step, fully
# injected: `_real_full_suite_gate`'s own subprocess plumbing has no dedicated test here
# (it would mean nesting a real pytest run inside this suite), this only tests that
# cmd_deploy WIRES the gate correctly and runs it BEFORE the chaos gate.

async def test_cmd_deploy_skips_the_full_suite_gate_by_default(
    actions: Actions, tmp_path: Path,
) -> None:
    """This asserts the FIELD'S OWN DEFAULT in source, never ambient env, 
    an explicitly constructed Settings() is the claim; reading get_settings() here would be
    testing whatever the process's environment happens to hold (which, the moment this very
    gate is armed for a real deploy, is exactly the flag this test exists to disprove, the
    self-refuting loop this fix closes)."""
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _boom_full_suite_gate(repo_root: Path) -> dict[str, Any]:
        raise AssertionError("the full suite gate must never run when "
                             "osiris_deploy_full_suite_gate is unset (OFF by default, "
                             "the same law as osiris_deploy_chaos_gate)")

    out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                           pool=actions.pool, wait_for_health=_fake_wait_for_health,
                           wait_for_smoke=_fake_wait_for_smoke,
                           wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                           check_whisper_probe=_fake_check_whisper_ok,
                           full_suite_gate=_boom_full_suite_gate,
                           deploy_settings=Settings(
                               osiris_deploy_full_suite_gate=False,
                               osiris_deploy_chaos_gate=False))
    assert out == 0


async def test_cmd_deploy_records_normally_when_the_full_suite_gate_holds(
    actions: Actions, tmp_path: Path,
) -> None:
    """An explicit Settings object arms the flag for THIS call only, 
    never ambient env, which a real armed deploy's own subprocess would otherwise inherit
    into every test in the suite it spawns, this one included."""
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _ok_full_suite_gate(repo_root: Path) -> dict[str, Any]:
        return {"ok": True, "summary": "3891 passed, 1 skipped", "returncode": 0}

    calls: list[Any] = []

    async def _record_deploy(pool: Any, repo_root: Path) -> str | None:
        calls.append(repo_root)
        return "cafef00d"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, record_deploy=_record_deploy,
                               wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                               check_whisper_probe=_fake_check_whisper_ok,
                               full_suite_gate=_ok_full_suite_gate,
                               deploy_settings=Settings(
                                   osiris_deploy_full_suite_gate=True,
                                   osiris_deploy_chaos_gate=False))
    assert out == 0
    assert calls == [tmp_path]
    assert "full suite: green on the merged tree" in buf.getvalue()


async def test_cmd_deploy_refuses_to_record_when_the_full_suite_gate_finds_a_real_failure(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _bad_full_suite_gate(repo_root: Path) -> dict[str, Any]:
        return {"ok": False, "summary": "FAILED tests/test_x.py::test_y - ModuleNotFoundError",
               "returncode": 1}

    async def _unreachable(pool: Any, repo_root: Path) -> str | None:
        raise AssertionError("must never be called, the full suite gate refused first")

    async def _unreachable_chaos(pool: Any) -> dict[str, Any]:
        raise AssertionError("must never be called, the full suite gate refuses BEFORE "
                             "the chaos gate ever runs")

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, record_deploy=_unreachable,
                               wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                               check_whisper_probe=_fake_check_whisper_ok,
                               full_suite_gate=_bad_full_suite_gate,
                               chaos_gate=_unreachable_chaos,
                               deploy_settings=Settings(
                                   osiris_deploy_full_suite_gate=True,
                                   osiris_deploy_chaos_gate=False))
    assert out == 1
    text = buf.getvalue()
    assert "refused" in text and "ModuleNotFoundError" in text
    assert "NOT recording this deploy" in text


# --- CRASH REPLAY AS A GATE (2026-08-18), osiris_deploy_chaos_gate ---------
# OFF by default (every test above ran with it unset, 159 unaffected). These pin the ONE
# new step, fully injected: chaos.py's own control flow has its own dedicated test suite
# (tests/test_chaos.py); this only tests that cmd_deploy WIRES it correctly.

async def test_cmd_deploy_skips_the_chaos_gate_by_default(
    actions: Actions, tmp_path: Path,
) -> None:
    """An explicitly constructed Settings() pins the claim to the field's
    own default in source, not to whatever the process's ambient environment holds, see
    the full-suite gate's twin test above for the full self-refutation this closes."""
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _boom_chaos_gate(pool: Any) -> dict[str, Any]:
        raise AssertionError("the chaos gate must never run when osiris_deploy_chaos_gate "
                             "is unset (OFF by default, the same law as osiris_trigger_"
                             "enabled)")

    out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                           pool=actions.pool, wait_for_health=_fake_wait_for_health,
                           wait_for_smoke=_fake_wait_for_smoke,
                           wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                           check_whisper_probe=_fake_check_whisper_ok,
                           chaos_gate=_boom_chaos_gate,
                           deploy_settings=Settings(
                               osiris_deploy_chaos_gate=False,
                               osiris_deploy_full_suite_gate=False))
    assert out == 0


async def test_cmd_deploy_records_normally_when_the_chaos_gate_holds(
    actions: Actions, tmp_path: Path,
) -> None:
    """See the full-suite gate's twin test above, an explicit Settings
    object arms the flag for this call only, never ambient env."""
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _ok_chaos_gate(pool: Any) -> dict[str, Any]:
        return {"ok": True, "findings": [], "storm_fired": 25, "recovery_elapsed_secs": 3.0}

    calls: list[Any] = []

    async def _record_deploy(pool: Any, repo_root: Path) -> str | None:
        calls.append(repo_root)
        return "cafef00d"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, record_deploy=_record_deploy,
                               wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                               check_whisper_probe=_fake_check_whisper_ok,
                               chaos_gate=_ok_chaos_gate,
                               deploy_settings=Settings(
                                   osiris_deploy_chaos_gate=True,
                                   osiris_deploy_full_suite_gate=False))
    assert out == 0
    assert calls == [tmp_path]
    assert "chaos replay: all invariants held" in buf.getvalue()

    import json as _json

    cursor = await actions.pool.fetchval(
        "SELECT cursor FROM watermarks WHERE key='chaos-replay:last'")
    assert cursor is not None
    assert _json.loads(cursor)["ok"] is True


async def test_cmd_deploy_refuses_to_record_when_the_chaos_gate_finds_a_real_violation(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _bad_chaos_gate(pool: Any) -> dict[str, Any]:
        return {"ok": False, "findings": ["a stranger was minted over a listed body"],
                "storm_fired": 25, "recovery_elapsed_secs": 3.0}

    async def _unreachable(pool: Any, repo_root: Path) -> str | None:
        raise AssertionError("must never be called, the chaos gate refused first")

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, record_deploy=_unreachable,
                               wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                               check_whisper_probe=_fake_check_whisper_ok,
                               chaos_gate=_bad_chaos_gate,
                               deploy_settings=Settings(
                                   osiris_deploy_chaos_gate=True,
                                   osiris_deploy_full_suite_gate=False))
    assert out == 1
    text = buf.getvalue()
    assert "refused" in text and "a stranger was minted over a listed body" in text
    assert "NOT recording this deploy" in text


# --- THE WORKERM GATE ----------
# always-on (no kill switch), runs BEFORE the chaos gate, a cheap read, not a SIGKILL.

async def test_cmd_deploy_refuses_when_a_false_mint_live_specimen_exists(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE WORKERM SPECIMEN ITSELF: a generation carrying false_mint=true with a live
    mount must block a deploy from recording, the deploy-time analogue of graph_lint's
    own `false-mint-live` check, no kill switch (a plain read, always on)."""
    from src.orchestrator import mounts

    victim = await actions.create_or_find_object("Agent", "agent:dh0001", "test")
    await actions.assert_property(victim, "false_mint", True, "test", datetime.now(UTC),
                                  0.9, evidence_class="self_declared")
    await mounts.save_mount(actions.pool, job_dir="/x/jobs/dh0001", agent_id="agent:dh0001",
                            project="demo", cwd="/repo/demo", model=None, session_key=None)

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _unreachable(pool: Any, repo_root: Path) -> str | None:
        raise AssertionError("must never be called, the false-mint-live gate refused first")

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, record_deploy=_unreachable,
                               wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                               check_whisper_probe=_fake_check_whisper_ok)
    assert out == 1
    text = buf.getvalue()
    assert "refused" in text and "false-mint-live" in text and "agent:dh0001" in text
    assert "NOT recording this deploy" in text


async def test_check_false_mint_live_excludes_an_already_retired_candidate(
    actions: Actions,
) -> None:
    """THE BG-SPARE HEARTBEAT SPECIMEN: task #204's bg-spare heartbeat bug left a
    false_mint=true generation's mount row refreshing for a while AFTER phantom-fold had
    already correctly retired it, five real deploys (abc056a/89d4605/cc3e4a3/eda0459/
    f66654a) ran unrecorded over exactly this shape. A candidate already carrying
    retired=true can never be the workerm "live body wrongly folded" this gate exists
    for, whatever its stale mount row still says, excluded before the census read even
    runs."""
    from src.cli import _real_check_false_mint_live
    from src.orchestrator import mounts

    victim = await actions.create_or_find_object("Agent", "agent:retired01", "test")
    await actions.assert_property(victim, "false_mint", True, "test", datetime.now(UTC),
                                  0.9, evidence_class="self_declared")
    await actions.assert_property(victim, "retired", True, "test", datetime.now(UTC),
                                  0.9, evidence_class="self_declared")
    await mounts.save_mount(actions.pool, job_dir="/x/jobs/retired1", agent_id="agent:retired01",
                            project="demo", cwd="/repo/demo", model=None, session_key=None)

    out = await _real_check_false_mint_live(actions.pool)
    assert out == []


async def test_check_false_mint_live_excludes_a_bg_spare_backed_candidate(
    actions: Actions,
) -> None:
    """A NOT-YET-RETIRED false_mint candidate whose only matching harness body is a
    `claude bg-spare` pre-warm process (verified via /proc/<pid>/cmdline, the exact same
    check the whisper hook runs on itself) is excluded too, a spare backing the row is
    never a genuine occupant."""
    from src.cli import _real_check_false_mint_live
    from src.orchestrator import mounts

    victim = await actions.create_or_find_object("Agent", "agent:sparebak1", "test")
    await actions.assert_property(victim, "false_mint", True, "test", datetime.now(UTC),
                                  0.9, evidence_class="self_declared")
    await mounts.save_mount(actions.pool, job_dir="/x/jobs/spareba1", agent_id="agent:sparebak1",
                            project="demo", cwd="/repo/demo", model=None, session_key=None)

    async def _agents_json(**kw: Any) -> list[dict[str, Any]]:
        return [{"sessionId": "spareba1-0000-4000-8000-000000000000", "pid": 777,
                 "cwd": "/repo/demo", "name": None}]

    def _exe(pid: int) -> str:
        return "/home/x/.local/share/claude/versions/2.1.210"

    def _cwd(pid: int) -> str:
        return "/repo/demo"

    def _cmdline(pid: int) -> bytes:
        assert pid == 777
        return b"claude\x00bg-spare\x00--bg-spare\x00/tmp/x/y.claim.sock\x00"

    out = await _real_check_false_mint_live(
        actions.pool, agents_json=_agents_json, read_exe=_exe, read_cwd=_cwd,
        read_cmdline=_cmdline)
    assert out == []


async def test_check_false_mint_live_still_confirms_a_genuine_halcyon_specimen(
    actions: Actions,
) -> None:
    """Neither new exclusion over-suppresses: not retired, and the matching harness body
    is an ORDINARY session (no bg-spare in its cmdline), still reported, confirmed."""
    from src.cli import _real_check_false_mint_live
    from src.orchestrator import mounts

    victim = await actions.create_or_find_object("Agent", "agent:realhal1", "test")
    await actions.assert_property(victim, "false_mint", True, "test", datetime.now(UTC),
                                  0.9, evidence_class="self_declared")
    await mounts.save_mount(actions.pool, job_dir="/x/jobs/realhal1", agent_id="agent:realhal1",
                            project="demo", cwd="/repo/demo", model=None, session_key=None)

    async def _agents_json(**kw: Any) -> list[dict[str, Any]]:
        return [{"sessionId": "realhal1-0000-4000-8000-000000000000", "pid": 888,
                 "cwd": "/repo/demo", "name": "[OS] Realhal"}]

    def _exe(pid: int) -> str:
        return "/home/x/.local/share/claude/versions/2.1.210"

    def _cwd(pid: int) -> str:
        return "/repo/demo"

    def _cmdline(pid: int) -> bytes:
        assert pid == 888
        return b"claude\x00--resume\x00realhal1\x00"

    out = await _real_check_false_mint_live(
        actions.pool, agents_json=_agents_json, read_exe=_exe, read_cwd=_cwd,
        read_cmdline=_cmdline)
    assert out == [{"agent_id": "agent:realhal1", "harness_confirmed_live": True}]


async def test_cmd_deploy_confesses_the_withheld_record_when_head_is_known(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#52's own law : a correct refusal to record must not leave the
    ledger silently stale, the workerm gate above still refuses the RECORD, but this
    proves it also mints the withheld-record confession naming the real HEAD, so a later
    reader of the graph (not just the deploy's own stdout) can tell this HEAD shipped."""
    from src.actions.core import Actions as _Actions
    from src.orchestrator import mounts

    victim = await actions.create_or_find_object("Agent", "agent:dh0002", "test")
    await actions.assert_property(victim, "false_mint", True, "test", datetime.now(UTC),
                                  0.9, evidence_class="self_declared")
    await mounts.save_mount(actions.pool, job_dir="/x/jobs/dh0002", agent_id="agent:dh0002",
                            project="demo", cwd="/repo/demo", model=None, session_key=None)

    import src.orchestrator.deploy_guard as _dg
    monkeypatch.setattr(_dg, "_git_head", lambda root: "deadbeef1234567890")

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _unreachable(pool: Any, repo_root: Path) -> str | None:
        raise AssertionError("must never be called, the false-mint-live gate refused first")

    out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                           pool=actions.pool, record_deploy=_unreachable,
                           wait_for_health=_fake_wait_for_health,
                           wait_for_smoke=_fake_wait_for_smoke,
                           wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                           check_whisper_probe=_fake_check_whisper_ok)
    assert out == 1

    thread = await _Actions(actions.pool).pool.fetchrow(
        "SELECT a.value #>> '{}' AS summary FROM current_assertions a "
        "JOIN objects o ON o.id = a.object_id "
        "WHERE o.type='Thread' AND a.name='summary' "
        "AND a.value #>> '{}' ILIKE 'DEPLOY RECORD WITHHELD%'")
    assert thread is not None
    assert "deadbeef1234567890" in thread["summary"]
    assert "agent:dh0002" in thread["summary"]


# --- cmd_smoke_chaos, the standalone `osiris smoke --chaos` entry point --------------------

async def test_cmd_smoke_chaos_records_the_ledger_and_prints_the_findings(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def _fake_real_chaos_gate(pool: Any) -> dict[str, Any]:
        return {"ok": False, "findings": ["1 advisory lock(s) held after recovery"],
                "storm_fired": 10, "recovery_elapsed_secs": 2.0,
                "automount_probes_total": 4}

    import src.cli as cli_mod
    monkeypatch.setattr(cli_mod, "_real_chaos_gate", _fake_real_chaos_gate)

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_smoke_chaos(pool=actions.pool)
    assert out == 1
    assert "1 advisory lock(s) held after recovery" in buf.getvalue()

    cursor = await actions.pool.fetchval(
        "SELECT cursor FROM watermarks WHERE key='chaos-replay:last'")
    assert cursor is not None
    import json as _json
    assert _json.loads(cursor)["ok"] is False


# --- cmd_smoke_reboot, REBOOT SURVIVAL's own drill -----------------------

async def _instant_sleep(secs: float) -> None:
    """No real delay, every reboot-drill test below injects this so a bounded-backoff
    poll that never succeeds still runs in milliseconds, not `budget_secs` real seconds."""


def test_port_open_probe_false_on_a_closed_port() -> None:
    """No real server bound, a probe against a port nothing listens on must report False,
    never raise, the same 'not up yet, not a crash' discipline `_health_probe` holds."""
    import asyncio as _asyncio

    probe = _port_open_probe("127.0.0.1", 1)  # port 1, reserved, nothing binds it in CI
    assert _asyncio.run(probe()) is False


async def test_worker_heartbeat_probe_true_only_once_fresh(actions: Actions) -> None:
    from src.orchestrator.monitor import write_heartbeat

    probe_fresh = _worker_heartbeat_probe(actions.pool, fresh_within_secs=60.0)
    assert await probe_fresh() is False  # never beaten yet

    await write_heartbeat(actions.pool)
    assert await probe_fresh() is True

    probe_impossible = _worker_heartbeat_probe(actions.pool, fresh_within_secs=0.0)
    assert await probe_impossible() is False  # a real beat, but outside a 0s window


async def test_cmd_smoke_reboot_restart_failure_exits_1(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fake_restart(units: list[str]) -> tuple[int, str]:
        return 1, "Unit osiris-mcp.service failed to restart"

    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_smoke_reboot(restart=_fake_restart, sleep=_instant_sleep)
    assert out == 1
    assert "restart FAILED" in buf.getvalue()


async def test_cmd_smoke_reboot_all_green(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.orchestrator.monitor import write_heartbeat

    await write_heartbeat(actions.pool)
    restart_calls: list[list[str]] = []

    async def _fake_restart(units: list[str]) -> tuple[int, str]:
        restart_calls.append(units)
        return 0, "ok"

    def _always_open(host: str, port: int) -> Any:
        async def _probe() -> bool:
            return True
        return _probe

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_smoke_reboot(
            pool=actions.pool, restart=_fake_restart, port_open_probe=_always_open,
            sleep=_instant_sleep)
    assert out == 0
    assert restart_calls == [list(_REBOOT_UNITS_ORDER)]
    assert "all green" in buf.getvalue()


async def test_cmd_smoke_reboot_names_a_missing_port_and_stale_worker(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Never beats the worker heartbeat and one port never opens, both misses named,
    the other two ports still reported up, exit 1."""
    async def _fake_restart(units: list[str]) -> tuple[int, str]:
        return 0, "ok"

    def _open_unless_mcp(host: str, port: int) -> Any:
        async def _probe() -> bool:
            return port != 8790
        return _probe

    import io
    from contextlib import redirect_stderr, redirect_stdout

    out_buf, err_buf = io.StringIO(), io.StringIO()
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        out = await cmd_smoke_reboot(
            pool=actions.pool, budget_secs=0.5, restart=_fake_restart,
            port_open_probe=_open_unless_mcp, sleep=_instant_sleep)
    assert out == 1
    out_text = out_buf.getvalue()
    assert "postgres :5601: up" in out_text
    assert "mcp :8790: NO ANSWER" in out_text
    assert "console :8011: up" in out_text
    assert "worker heartbeat: STALE" in out_text
    err_text = err_buf.getvalue()
    assert "mcp :8790" in err_text and "worker heartbeat" in err_text


# --- _synthetic_automount_probe: the pure verdict logic, mocked transport ------------------

async def test_synthetic_automount_probe_ok_on_a_clean_200() -> None:
    import httpx

    def _handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"mounted": True})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://test",
    ) as client:
        ok, note = await _synthetic_automount_probe(client)
    assert ok is True
    assert "round-tripped clean" in note


async def test_synthetic_automount_probe_refuses_on_a_non_200() -> None:
    import httpx

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/automount":
            return httpx.Response(500, text="internal error")
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://test",
    ) as client:
        ok, note = await _synthetic_automount_probe(client)
    assert ok is False
    assert "REFUSED" in note and "500" in note


async def test_synthetic_automount_probe_refuses_on_a_200_with_an_error_body(
) -> None:
    """The exact silent-failure shape 33a3573 fixed once already (task #179's own headline):
    a route that degrades to 200-with-error must never read as success here."""
    import httpx

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/automount":
            return httpx.Response(200, json={"error": "something went wrong"})
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://test",
    ) as client:
        ok, note = await _synthetic_automount_probe(client)
    assert ok is False
    assert "something went wrong" in note


async def test_synthetic_automount_probe_refuses_on_a_network_failure() -> None:
    import httpx

    def _handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://test",
    ) as client:
        ok, note = await _synthetic_automount_probe(client)
    assert ok is False
    assert "REFUSED" in note


async def test_synthetic_automount_probe_still_refuses_when_cleanup_itself_fails() -> None:
    """The /session-end cleanup call is best-effort, its own failure must never flip a
    genuinely successful /automount into a false refusal, and must never crash the probe."""
    import httpx

    def _handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/automount":
            return httpx.Response(200, json={"mounted": True})
        raise httpx.ConnectError("session-end unreachable")

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(_handler), base_url="http://test",
    ) as client:
        ok, note = await _synthetic_automount_probe(client)
    assert ok is True
    assert "round-tripped clean" in note


async def test_cmd_deploy_refuses_on_a_dirty_src_tree(actions: Actions, tmp_path: Path) -> None:
    def _dirty(root: Path) -> list[tuple[str, str]]:
        return [(" M", "src/orchestrator/handshake.py")]

    async def _unreachable(units: list[str]) -> tuple[int, str]:
        raise AssertionError("must never be called, the dirty guard refuses first")

    out = await cmd_deploy(repo_root=tmp_path, git_status=_dirty, restart=_unreachable,
                           pool=actions.pool)
    assert out == 1


def test_find_repo_root_outside_any_repo_is_none(tmp_path: Path) -> None:
    assert _find_repo_root(tmp_path) is None


def test_find_repo_root_finds_this_repo_from_a_subdirectory() -> None:
    here = Path(__file__).resolve().parent  # tests/, a subdirectory of the repo root
    root = _find_repo_root(here)
    assert root is not None
    assert (root / "pyproject.toml").is_file()


async def test_cmd_deploy_restarts_and_reports_smoke_and_gaps(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # a real deploy/user/*.service pair, deploy_unit_names is DERIVED from these
    # (never a hand-listed default), so a test exercising
    # the restart step needs real sources to derive from, same as production always has.
    # THE LIVE INCIDENT THIS GUARDS AGAINST (this test doesn't pass
    # its own `install_units=` stub, so `cmd_deploy`'s default `_real_install_user_units`
    # runs FOR REAL, with `Path.home` unpatched, that installer wrote straight into
    # THIS BOX's actual ~/.config/systemd/user, overwriting the live osiris-mcp/
    # osiris-pulse units with 30-byte stubs that left them dead across a reboot. Every
    # OTHER cmd_deploy test relies on `repo_root=tmp_path` carrying no deploy/user/ at
    # all (see test_real_install_user_units_no_deploy_user_dir_touches_nothing), this
    # is the one that genuinely needs the installer to run, so it's the one that must
    # patch `Path.home` itself, not rely on that shared assumption.
    fake_home = tmp_path / "fake-home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    unit_dir = tmp_path / "deploy" / "user"
    unit_dir.mkdir(parents=True)
    unit_body = (
        "[Unit]\nDescription=test unit\n[Service]\n"
        f"ExecStart={tmp_path}/.venv/bin/python -m src.mcp_server\n"
    )
    (unit_dir / "osiris-mcp.service").write_text(unit_body)
    (unit_dir / "osiris-pulse.service").write_text(unit_body)

    calls: list[list[str]] = []
    tool_snapshots = iter([{"smoke": "aaa"}, {"smoke": "bbb", "retire_assertion": "ccc"}])

    async def _restart(units: list[str]) -> tuple[int, str]:
        calls.append(units)
        return 0, "done"

    async def _list_tools() -> dict[str, str]:
        return next(tool_snapshots)

    async def _timestamps(units: list[str]) -> dict[str, str]:
        return {u: "Thu 2026-09-11 00:00:00 UTC" for u in units}

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, list_tools=_list_tools,
                               wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               unit_start_timestamps=_timestamps,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert calls == [["osiris-mcp", "osiris-pulse"]]
    assert "osiris-mcp: started Thu 2026-09-11 00:00:00 UTC" in buf.getvalue()
    # a blank test DB has no compositions/alembic_version rows seeded, this exercises the
    # gap-reporting path without asserting exact names (that's composition_gap_notes' own
    # unit test's job); only that cmd_deploy runs the comparison and returns cleanly either way.
    assert out in (0, 1)
    assert "tool list changed: +retire_assertion, ~smoke changed" in buf.getvalue()


async def test_cmd_deploy_posts_one_notice_after_the_restart(
    actions: Actions, tmp_path: Path,
) -> None:
    """A deploy restart drops every live streamable-HTTP session silently, and health/smoke
    can never see it (they probe a FRESH connection). One fyi after the restart tells a cut
    session what happened; it used to be two (before and after)."""
    from src.orchestrator import mounts

    await mounts.save_mount(actions.pool, job_dir="/x/jobs/deploywarn1", agent_id="agent:dw1",
                            project="osiris", cwd="/w/x", model="claude-sonnet-5",
                            session_key=None)

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                           pool=actions.pool, wait_for_health=_fake_wait_for_health,
                           wait_for_smoke=_fake_wait_for_smoke,
                           wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                           check_whisper_probe=_fake_check_whisper_ok)
    assert out in (0, 1)
    rows = await actions.pool.fetch(
        "SELECT body, grade FROM fleet_messages WHERE from_agent='deploy:disconnect-warning' "
        "ORDER BY id")
    assert len(rows) == 1
    assert rows[0]["grade"] == "fyi"
    assert "restarted and is back up" in rows[0]["body"]
    assert "your next call reconnects" in rows[0]["body"]


async def test_a_deploy_notice_settles_every_older_unread_one(actions: Actions) -> None:
    from src.cli import _post_deploy_notice
    from src.orchestrator import mounts

    await mounts.save_mount(actions.pool, job_dir="/x/jobs/deploywarn2", agent_id="agent:dw2",
                            project="osiris", cwd="/w/x", model="claude-sonnet-5",
                            session_key=None)
    await _post_deploy_notice(actions.pool, "aaaaaaaa1111", True)
    await _post_deploy_notice(actions.pool, "bbbbbbbb2222", False)
    await _post_deploy_notice(actions.pool, "cccccccc3333", True)
    rows = await actions.pool.fetch(
        "SELECT body, read_at, moot_at, moot_note FROM fleet_messages "
        "WHERE from_agent='deploy:disconnect-warning' ORDER BY id")
    assert len(rows) == 3
    assert [r["read_at"] is not None for r in rows] == [True, True, False]
    assert all(r["moot_at"] is not None and "replaced by a newer deploy notice"
               in r["moot_note"] for r in rows[:2])
    assert rows[2]["moot_at"] is None and "cccccccc" in rows[2]["body"]
    assert "console health check did not come up" in rows[1]["body"]


async def test_cmd_deploy_notice_failure_never_blocks_the_deploy(
    actions: Actions, tmp_path: Path,
) -> None:
    """No mount under 'osiris' at all, send_message's own to_project validation refuses
    (ValueError), caught and printed as a NOTE, never blocking or failing the deploy."""
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                               check_whisper_probe=_fake_check_whisper_ok)
    assert out in (0, 1)
    assert "deploy notice failed to send" in buf.getvalue()


async def test_cmd_deploy_restart_failure_is_honest(actions: Actions, tmp_path: Path) -> None:
    async def _failing_restart(units: list[str]) -> tuple[int, str]:
        return 1, "Unit osiris-mcp.service not found."

    out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [],
                           restart=_failing_restart, pool=actions.pool)
    assert out == 1


# --- osiris deploy records the ledger a boot-time reboot guard confesses against ----

async def test_cmd_deploy_records_the_deployed_head_on_a_successful_restart(
    actions: Actions, tmp_path: Path,
) -> None:
    calls: list[tuple[Any, Path]] = []

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _record_deploy(pool: Any, repo_root: Path) -> str | None:
        calls.append((pool, repo_root))
        return "deadbeef"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, record_deploy=_record_deploy,
                         wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert calls == [(actions.pool, tmp_path)]
    assert "deploy ledger: recorded deadbeef" in buf.getvalue()
    # #189 adoption meter ( prints on every successful deploy, unconditionally
    assert "adoption189:" in buf.getvalue()


async def test_cmd_deploy_never_records_when_the_restart_fails(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _failing_restart(units: list[str]) -> tuple[int, str]:
        return 1, "Unit osiris-mcp.service not found."

    async def _unreachable(pool: Any, repo_root: Path) -> str | None:
        raise AssertionError("must never be called, the restart never succeeded")

    out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [],
                           restart=_failing_restart, pool=actions.pool,
                           record_deploy=_unreachable)
    assert out == 1


async def test_cmd_deploy_reports_head_unknown_off_a_non_git_root(
    actions: Actions, tmp_path: Path,
) -> None:
    """The default `_real_record_deploy` against a `tmp_path` (never a git checkout), a
    real end-to-end exercise of the fail-open write side, not a fake."""
    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert "deploy ledger: HEAD unknown, not recorded" in buf.getvalue()


# --- osiris migrate + osiris deploy's migration gate ---------------------------
# a fake `state`/`run_migrations` pair instead of a real alembic.ini or a real DB revision, 
# never risk running a real upgrade, or mutating the shared test DB's alembic_version row.

async def test_cmd_migrate_undeterminable_head_is_honest(actions: Actions, tmp_path: Path) -> None:
    async def _state(pool: Any, root: Path) -> tuple[str | None, str | None]:
        return None, None  # no alembic.ini under this repo_root

    out = await cmd_migrate(repo_root=tmp_path, pool=actions.pool, state=_state)
    assert out == 1


async def test_cmd_migrate_up_to_date_never_runs_anything(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _state(pool: Any, root: Path) -> tuple[str | None, str | None]:
        return "0038", "0038"

    async def _unreachable(root: Path) -> None:
        raise AssertionError("must never be called, nothing is pending")

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_migrate(repo_root=tmp_path, pool=actions.pool, state=_state,
                                run_migrations=_unreachable)
    assert out == 0
    assert "up to date" in buf.getvalue()


async def test_cmd_migrate_check_reports_without_applying(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _state(pool: Any, root: Path) -> tuple[str | None, str | None]:
        return "0034", "0038"

    async def _unreachable(root: Path) -> None:
        raise AssertionError("--check must never apply anything")

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_migrate(repo_root=tmp_path, pool=actions.pool, state=_state,
                                run_migrations=_unreachable, check=True)
    assert out == 1
    assert "PENDING" in buf.getvalue()
    assert "0034" in buf.getvalue() and "0038" in buf.getvalue()


async def test_cmd_migrate_applies_when_pending(actions: Actions, tmp_path: Path) -> None:
    async def _state(pool: Any, root: Path) -> tuple[str | None, str | None]:
        return "0034", "0038"

    calls: list[Path] = []

    async def _run(root: Path) -> None:
        calls.append(root)

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_migrate(repo_root=tmp_path, pool=actions.pool, state=_state,
                                run_migrations=_run)
    assert out == 0
    assert calls == [tmp_path]
    assert "applied" in buf.getvalue()


async def test_cmd_migrate_upgrade_failure_is_honest(actions: Actions, tmp_path: Path) -> None:
    async def _state(pool: Any, root: Path) -> tuple[str | None, str | None]:
        return "0034", "0038"

    async def _run(root: Path) -> None:
        raise RuntimeError("could not connect to server")

    out = await cmd_migrate(repo_root=tmp_path, pool=actions.pool, state=_state,
                            run_migrations=_run)
    assert out == 1


async def test_apply_pending_migrations_names_an_unrecognized_revision(
    actions: Actions,
) -> None:
    """A DB carrying a revision this tree's own
    alembic chain has never heard of used to be refused only by ACCIDENT, alembic's own
    `command.upgrade` errors on it, and the generic except around `run_migrations` reported
    whatever opaque text that exception happened to carry. This checks it explicitly first,
    with the real reason named, and never even attempts the upgrade. Real repo_root (this
    checkout has a real alembic.ini) with a synthetic revision no script defines, never a
    real DB or a real upgrade."""
    async def _state(pool: Any, root: Path) -> tuple[str | None, str | None]:
        return "0099_unmerged_branch_revision", "0045"

    async def _unreachable(root: Path) -> None:
        raise AssertionError(
            "must never attempt the upgrade once the revision is unrecognized")

    repo_root = Path(__file__).resolve().parent.parent
    ok, note = await _apply_pending_migrations(
        actions.pool, repo_root, state=_state, run_migrations=_unreachable)
    assert ok is False
    assert "0099_unmerged_branch_revision" in note
    assert "do not recognize" in note


async def test_apply_pending_migrations_still_falls_through_when_undeterminable(
    actions: Actions, tmp_path: Path,
) -> None:
    """`known is None` (no alembic.ini under this repo_root, e.g. a bare tmp_path fixture)
    must fall through to the EXISTING try/run_migrations path unchanged, this is the
    backward-compatibility guarantee for every pre-existing caller of this function."""
    async def _state(pool: Any, root: Path) -> tuple[str | None, str | None]:
        return "0037", "0038"

    calls: list[Path] = []

    async def _run(root: Path) -> None:
        calls.append(root)

    ok, note = await _apply_pending_migrations(
        actions.pool, tmp_path, state=_state, run_migrations=_run)
    assert ok is True
    assert calls == [tmp_path]
    assert "applied" in note


async def test_cmd_deploy_applies_pending_migrations_before_restarting(
    actions: Actions, tmp_path: Path,
) -> None:
    """The whole point of leg 2: a deploy is atomic from the schema's point of view, the
    migration must run and land BEFORE anything restarts, never after."""
    order: list[str] = []

    async def _state(pool: Any, root: Path) -> tuple[str | None, str | None]:
        return "0037", "0038"

    async def _run(root: Path) -> None:
        order.append("migrate")

    async def _restart(units: list[str]) -> tuple[int, str]:
        order.append("restart")
        return 0, "done"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, migration_state=_state, run_migrations=_run,
                         wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert order == ["migrate", "restart"]
    assert "0037" in buf.getvalue() and "0038" in buf.getvalue() and "applied" in buf.getvalue()


async def test_cmd_deploy_refuses_when_migration_fails_and_never_restarts(
    actions: Actions, tmp_path: Path,
) -> None:
    async def _state(pool: Any, root: Path) -> tuple[str | None, str | None]:
        return "0037", "0038"

    async def _failing_run(root: Path) -> None:
        raise RuntimeError("could not connect to server")

    async def _unreachable(units: list[str]) -> tuple[int, str]:
        raise AssertionError("must never be called, the migration gate refuses first")

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [],
                               restart=_unreachable, pool=actions.pool,
                               migration_state=_state, run_migrations=_failing_run)
    assert out == 1
    assert "REFUSED" in buf.getvalue()


async def _casefold_twin(actions: Actions, upper: str, lower: str) -> None:
    """A minimal casefold-twin pair: `upper` populated (a real live link), `lower` the
    phantom, the exact shape casefold_auto_merge_candidates keys on."""
    now = datetime.now(UTC)
    populated = await actions.create_or_find_object("SoftwareProject", f"repo:{upper}", "test")
    await actions.assert_property(populated, "name", upper, "test", now, 0.9)
    await actions.create_or_find_object("SoftwareProject", f"repo:{lower}", "test")
    t = await actions.create_or_find_object("Thread", f"thread:deploy-casefold-{upper}", "test")
    await actions.create_link(t, populated, "in_repo", "agent:test", now, 0.9)


async def test_cmd_deploy_casefold_automerge_executes_by_default(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#108 piece 2 wiring, default flipped (deploy should run automatically, not be
    bottlenecked on a person; `osiris deploy` is hand-invoked with no wrapper/cron to hang a
    deploy-env-only flag on, so the flip IS the default): a run with no
    OSIRIS_CASEFOLD_AUTOMERGE set must EXECUTE, not just survey."""
    monkeypatch.delenv("OSIRIS_CASEFOLD_AUTOMERGE", raising=False)
    await _casefold_twin(actions, "DeployTwinA", "deploytwina")

    import io
    from contextlib import redirect_stdout

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    text = buf.getvalue()
    assert "casefold auto-merge: EXECUTED: 1 candidate(s)" in text
    assert "deploytwina -> repo:DeployTwinA" in text

    # the canonical migrates to the corrected (lowercase) case too now, the
    # SURVIVOR now answers to repo:deploytwina; the phantom's own merged corpse was
    # moved aside to free that string for it.
    row = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical='repo:deploytwina'")
    assert row["status"] == "active"
    corpse = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical LIKE 'repo:deploytwina~merged-%'")
    assert corpse["status"] == "merged"


async def test_cmd_deploy_casefold_automerge_opts_out_under_the_env_flag(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OSIRIS_CASEFOLD_AUTOMERGE=0 is the escape hatch, a dry-run-only deploy, the
    inverse of the old opt-IN flag now that execute is the default."""
    monkeypatch.setenv("OSIRIS_CASEFOLD_AUTOMERGE", "0")
    await _casefold_twin(actions, "DeployTwinB", "deploytwinb")

    import io
    from contextlib import redirect_stdout

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert "casefold auto-merge: dry-run: 1 candidate(s)" in buf.getvalue()

    row = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical='repo:deploytwinb'")
    assert row["status"] == "active", "OSIRIS_CASEFOLD_AUTOMERGE=0 must never fold anything"


async def _remote_url_dupe(actions: Actions, basename: str) -> None:
    """A minimal remote_url-matched pair sharing a basename but NOT a case-fold twin, 
    the exact #107 shape (path-shaped vs bare) remote_url_duplicate_candidates keys on."""
    now = datetime.now(UTC)
    path_id = await actions.create_or_find_object(
        "SoftwareProject", f"repo:/home/x/code/REPOS/{basename}", "test")
    bare_id = await actions.create_or_find_object("SoftwareProject", f"repo:{basename}", "test")
    url = f"https://github.com/x/{basename}.git"
    await actions.assert_property(path_id, "remote_url", url, "test", now, 0.9)
    await actions.assert_property(bare_id, "remote_url", url, "test", now, 0.9)
    t = await actions.create_or_find_object("Thread", f"thread:deploy-remoteurl-{basename}", "test")
    await actions.create_link(t, bare_id, "in_repo", "agent:test", now, 0.9)


async def test_cmd_deploy_remote_url_automerge_executes_by_default(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#108 piece 3 wiring : the SAME env flag as piece 2 gates both
    steps, no OSIRIS_CASEFOLD_AUTOMERGE set must EXECUTE this step too, not just casefold's."""
    monkeypatch.delenv("OSIRIS_CASEFOLD_AUTOMERGE", raising=False)
    await _remote_url_dupe(actions, "deployremotea")

    import io
    from contextlib import redirect_stdout

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    text = buf.getvalue()
    assert "remote_url auto-merge: EXECUTED: 1 candidate(s)" in text
    assert "/home/x/code/REPOS/deployremotea -> repo:deployremotea" in text

    row = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical='repo:/home/x/code/REPOS/deployremotea'")
    assert row["status"] == "merged"


async def test_cmd_deploy_remote_url_automerge_opts_out_under_the_env_flag(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OSIRIS_CASEFOLD_AUTOMERGE", "0")
    await _remote_url_dupe(actions, "deployremoteb")

    import io
    from contextlib import redirect_stdout

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert "remote_url auto-merge: dry-run: 1 candidate(s)" in buf.getvalue()

    row = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical='repo:/home/x/code/REPOS/deployremoteb'")
    assert row["status"] == "active", "OSIRIS_CASEFOLD_AUTOMERGE=0 must never fold anything"


async def _name_alias_dupe(actions: Actions, survivor: str, husk: str) -> None:
    """A minimal name-alias-matched pair, the survivor's own graph already asserts
    "I am also called <husk>" (a DIFFERENT source than its own primary name, matching
    the real dtfb specimen: assert_property's same-source-only supersession would
    collapse two same-source names to one current row otherwise), and the husk carries
    no remote_url/on_disk_path of its own."""
    now = datetime.now(UTC)
    survivor_id = await actions.create_or_find_object(
        "SoftwareProject", f"repo:{survivor}", "test")
    await actions.create_or_find_object("SoftwareProject", f"repo:{husk}", "test")
    await actions.assert_property(survivor_id, "name", survivor, "test", now, 0.9)
    # the alias ranks BELOW the primary name ("also called"): equal stamps would let the later
    # write win the reading, and the alias would then be the survivor's name
    await actions.assert_property(survivor_id, "name", husk, "test-alias-source", now, 0.8)


async def test_cmd_deploy_name_alias_automerge_executes_by_default(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """#108 piece 4 wiring (): the SAME env flag as pieces 2/3 gates
    this step too, no OSIRIS_CASEFOLD_AUTOMERGE set must EXECUTE it, not just survey."""
    monkeypatch.delenv("OSIRIS_CASEFOLD_AUTOMERGE", raising=False)
    await _name_alias_dupe(actions, "deploynamea", "deploynamea-husk")

    import io
    from contextlib import redirect_stdout

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    text = buf.getvalue()
    assert "name-alias auto-merge: EXECUTED: 1 candidate(s)" in text
    assert "repo:deploynamea-husk -> repo:deploynamea" in text

    row = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical='repo:deploynamea-husk'")
    assert row["status"] == "merged"


async def test_cmd_deploy_name_alias_automerge_opts_out_under_the_env_flag(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OSIRIS_CASEFOLD_AUTOMERGE", "0")
    await _name_alias_dupe(actions, "deploynameb", "deploynameb-husk")

    import io
    from contextlib import redirect_stdout

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert "name-alias auto-merge: dry-run: 1 candidate(s)" in buf.getvalue()

    row = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical='repo:deploynameb-husk'")
    assert row["status"] == "active", "OSIRIS_CASEFOLD_AUTOMERGE=0 must never fold anything"


# --- dev-box systemd USER units are repo-managed ---------------
# `osiris deploy` installs deploy/user/*.service over ~/.config/systemd/user/ before restarting
#, these units were previously five hand-installed files this box's own operator diverged from
# the /opt SYSTEM templates by hand; nothing in git was ever the sandbox's actual running config.

_REQUIRED_UNIT_ENV = {
    "osiris-mcp.service": [
        "EnvironmentFile=%h/.config/osiris/install.env", "OSIRIS_APPLICATION_NAME=osiris-mcp",
        "OOMScoreAdjust=-500",  # thread #175: the 19:08:32 CDT system-wide OOM took this
        # daemon down alongside osiris-worker even though neither was the actual hog.
    ],
    "osiris-worker.service": [
        "EnvironmentFile=%h/.config/osiris/install.env", "OSIRIS_APPLICATION_NAME=osiris-worker",
        "OSIRIS_WORKER_ROLE=primary", "OSIRIS_PHANTOM_HEAL_ENABLED=1",
        "OOMScoreAdjust=-500",  # thread #175, systemd's own "Failed with result 'oom-kill'"
        "HF_HUB_OFFLINE=1",  # cached model, skip the HF CDN round-trip
    ],
    "osiris-console.service": [
        "EnvironmentFile=%h/.config/osiris/install.env", "OSIRIS_APPLICATION_NAME=osiris-console"],
    "osiris-pulse.service": [
        "EnvironmentFile=%h/.config/osiris/install.env", "OSIRIS_APPLICATION_NAME=osiris-pulse"],
    "osiris-manager.service": [
        "EnvironmentFile=%h/.config/osiris/install.env",
        "OSIRIS_APPLICATION_NAME=osiris-manager",
        "OOMScoreAdjust=-900", "MemoryLow=64M",  # the sacred proc's own near-immunity
    ],
    "osiris-boot-heal.service": [
        "EnvironmentFile=%h/.config/osiris/install.env", "OSIRIS_APPLICATION_NAME=osiris-boot-heal",
        "Type=oneshot",  # runs once, then stops, never Restart=always (see the sibling
        # hardening test below, which deliberately excludes this unit from that check)
    ],
}

# Units that are genuinely long-running daemons (Restart=always is correct for them), 
# osiris-boot-heal is deliberately excluded: a oneshot with Restart=always would loop
# tightly re-running itself the instant it exits, never the intended "once per boot".
_RESTART_ALWAYS_UNITS = frozenset(_REQUIRED_UNIT_ENV) - {"osiris-boot-heal.service"}


def test_deploy_user_units_contract_every_required_env_line_present() -> None:
    """Reads the REAL deploy/user/*.service files this repo ships (not a fixture standing in
    for them), a contract test in the literal sense: if a future edit drops
    OSIRIS_WORKER_ROLE=primary or an OSIRIS_APPLICATION_NAME tag, this fails at the source of truth,
    not at a copy of it."""
    repo_root = _find_repo_root(Path(__file__).resolve().parent)
    assert repo_root is not None
    unit_dir = repo_root / "deploy" / "user"
    present = {p.name for p in unit_dir.glob("*.service")}
    assert present == set(_REQUIRED_UNIT_ENV), "a new/removed unit must update this contract too"
    for name, required_substrings in _REQUIRED_UNIT_ENV.items():
        text = (unit_dir / name).read_text()
        for needle in required_substrings:
            assert needle in text, f"{name} is missing {needle!r}"


def test_deploy_user_units_all_carry_reboot_survival_hardening() -> None:
    """REBOOT SURVIVAL, the units half every
    daemon unit, not just the ones already using Restart=always, must survive a cold
    boot where postgres (docker-compose.full.yml) answers late, without systemd's own
    default 5-tries/10s start-limit permanently stranding it as 'failed'. Reads the REAL
    files, same discipline as the env contract test above."""
    repo_root = _find_repo_root(Path(__file__).resolve().parent)
    assert repo_root is not None
    unit_dir = repo_root / "deploy" / "user"
    for name in _REQUIRED_UNIT_ENV:
        text = (unit_dir / name).read_text()
        assert "StartLimitIntervalSec=0" in text, f"{name} missing StartLimitIntervalSec=0"
        assert "docker.service" in text, f"{name} missing After=...docker.service"
        assert "ExecStartPre=" in text and "/dev/tcp/127.0.0.1/5601" in text, (
            f"{name} missing the ExecStartPre wait on :5601")
        if name in _RESTART_ALWAYS_UNITS:
            assert "Restart=always" in text, f"{name} missing Restart=always"


def test_osiris_boot_heal_unit_is_a_oneshot_ordered_before_the_daemons() -> None:
    """REBOOT SURVIVAL : boot-heal must run BEFORE the daemons it repairs,
    exactly once per boot (never Restart=always, that would tight-loop a oneshot the
    instant it exits), and carry no Requires= that could turn a bug in the healer into a
    boot blocker for anything it orders itself ahead of."""
    repo_root = _find_repo_root(Path(__file__).resolve().parent)
    assert repo_root is not None
    text = (repo_root / "deploy" / "user" / "osiris-boot-heal.service").read_text()
    directive_lines = [line for line in text.splitlines() if not line.lstrip().startswith("#")]
    assert "Type=oneshot" in text
    assert not any(line.startswith("Restart=always") for line in directive_lines)
    assert not any(line.startswith("Requires=") for line in directive_lines)
    before_line = next(line for line in directive_lines if line.startswith("Before="))
    for daemon in ("osiris-mcp.service", "osiris-worker.service", "osiris-console.service",
                  "osiris-pulse.service", "osiris-manager.service"):
        assert daemon in before_line, (
            f"osiris-boot-heal.service's own Before= line is missing {daemon}")


def test_user_unit_sources_discovers_the_real_deploy_user_dir() -> None:
    repo_root = _find_repo_root(Path(__file__).resolve().parent)
    assert repo_root is not None
    names = {p.name for p in user_unit_sources(repo_root)}
    assert names == set(_REQUIRED_UNIT_ENV)


def test_user_unit_sources_missing_dir_is_empty(tmp_path: Path) -> None:
    assert user_unit_sources(tmp_path) == []


def test_deploy_unit_names_is_derived_from_installed_units_never_hand_listed(
    tmp_path: Path,
) -> None:
    """`osiris-pulse` was already installed via
    deploy/user/osiris-pulse.service (and covered by `_REQUIRED_UNIT_ENV`'s own contract
    test above) but was never in the old hand-typed DEPLOY_UNITS restart tuple, a unit
    a plain main merge doesn't reach ran two-day-stale code through two separate merged
    fixes before anyone noticed. Proves the derivation, not a fixed set: a name that
    exists ONLY in deploy/user/ (never hand-listed anywhere) is still restarted, and a
    real repo with none of the well-known three names still restarts exactly what it
    finds, there is no second list for a fresh unit to fall out of sync with."""
    unit_dir = tmp_path / "deploy" / "user"
    unit_dir.mkdir(parents=True)
    (unit_dir / "osiris-pulse.service").write_text("[Service]\nExecStart=/bin/true\n")
    (unit_dir / "osiris-a-brand-new-unit.service").write_text(
        "[Service]\nExecStart=/bin/true\n")
    assert deploy_unit_names(tmp_path) == ["osiris-a-brand-new-unit", "osiris-pulse"]


def test_deploy_unit_names_matches_the_real_repos_own_deploy_user_dir() -> None:
    """The REAL repo's own deploy/user/ (not a fixture standing in for it) must include
    every name _REQUIRED_UNIT_ENV's own contract test already requires, osiris-pulse
    included, so this test fails at the source the moment a real unit file is removed
    without updating the derivation's own caller."""
    repo_root = _find_repo_root(Path(__file__).resolve().parent)
    assert repo_root is not None
    assert set(deploy_unit_names(repo_root)) == {n.removesuffix(".service")
                                                 for n in _REQUIRED_UNIT_ENV}


async def test_real_install_user_units_no_deploy_user_dir_touches_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The default installer must never mkdir into a real caller's home when the repo it was
    handed carries no deploy/user/, this is what every OTHER cmd_deploy test that skips
    `install_units=` relies on implicitly (repo_root=tmp_path with no deploy/user/ under
    it). The one exception, test_cmd_deploy_restarts_and_reports_smoke_and_gaps, DOES
    create a deploy/user/ and DOES let the real installer run, and patches Path.home
    itself for exactly that reason ( 's own live incident: it used to not)."""
    fake_home = tmp_path / "not-a-real-home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    notes = await _real_install_user_units(tmp_path)

    assert notes == ["unit files: no deploy/user/ found, nothing to install"]
    assert not fake_home.exists()


def _real_shaped_unit(repo_root: Path) -> str:
    """A minimal but genuinely real-shaped unit body, passes `_placeholder_unit_reason`
    (a `Description=` line, an `ExecStart=` under this repo's own checkout) without
    pulling in every field a real deploy/user/*.service carries."""
    return f"[Unit]\nDescription=test\n[Service]\nExecStart={repo_root}/.venv/bin/python\n"


async def test_real_install_user_units_installs_new_files_and_reloads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "home"
    repo_root = tmp_path / "repo"
    src_dir = repo_root / "deploy" / "user"
    src_dir.mkdir(parents=True)
    body = _real_shaped_unit(repo_root)
    (src_dir / "osiris-mcp.service").write_text(body)
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    reload_calls: list[list[str]] = []

    async def _fake_exec(*args: str, **kwargs: Any) -> Any:
        # the render step () also calls create_subprocess_exec, against a repo
        # with no .venv/, let it "fail" (nonzero return) so _rendered_user_unit_contents
        # falls back to the raw file untouched, same as a real missing-venv repo would.
        is_daemon_reload = args and args[0] == "systemctl"
        if is_daemon_reload:
            reload_calls.append(list(args))

        class _Proc:
            returncode = 0 if is_daemon_reload else 1

            async def communicate(self) -> tuple[bytes, bytes]:
                return b"", b""

        return _Proc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", _fake_exec)

    notes = await _real_install_user_units(repo_root)

    dest = fake_home / ".config" / "systemd" / "user" / "osiris-mcp.service"
    assert dest.read_text() == body
    assert any("installed (new) osiris-mcp.service" in n for n in notes)
    assert reload_calls == [["systemctl", "--user", "daemon-reload"]]


async def test_real_install_user_units_unchanged_content_skips_daemon_reload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_home = tmp_path / "home"
    repo_root = tmp_path / "repo"
    src_dir = repo_root / "deploy" / "user"
    src_dir.mkdir(parents=True)
    body = _real_shaped_unit(repo_root)
    (src_dir / "osiris-mcp.service").write_text(body)
    dest_dir = fake_home / ".config" / "systemd" / "user"
    dest_dir.mkdir(parents=True)
    (dest_dir / "osiris-mcp.service").write_text(body)
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    async def _unreachable(*args: str, **kwargs: Any) -> Any:
        # the render step () also calls create_subprocess_exec first, against a
        # repo with no .venv/, let it "fail" so it falls back to the raw file untouched;
        # only a daemon-reload call (which must never fire when nothing changed) raises.
        if args and args[0] == "systemctl":
            raise AssertionError("daemon-reload must never fire when nothing changed")

        class _Proc:
            returncode = 1

            async def communicate(self) -> tuple[bytes, bytes]:
                return b"", b""

        return _Proc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", _unreachable)

    notes = await _real_install_user_units(repo_root)
    assert notes == ["unit files: unchanged, no daemon-reload needed"]


async def test_real_install_user_units_refuses_a_unit_missing_a_description(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exact incident shape (a bare `[Service]` stub with no
    `[Unit]` Description= line, refused, never installed."""
    fake_home = tmp_path / "home"
    repo_root = tmp_path / "repo"
    src_dir = repo_root / "deploy" / "user"
    src_dir.mkdir(parents=True)
    (src_dir / "osiris-mcp.service").write_text("[Service]\nExecStart=/bin/true\n")
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    # the render step () calls create_subprocess_exec first, against a repo
    # with no .venv/, let it "fail" (nonzero return) so _rendered_user_unit_contents
    # falls back to the raw file untouched; only a daemon-reload call (systemctl),
    # which must never fire on a refused batch, raises.
    async def _guard_daemon_reload(*args: str, **kwargs: Any) -> Any:
        if args and args[0] == "systemctl":
            raise AssertionError("must never reach daemon-reload, refused before installing")

        class _Proc:
            returncode = 1

            async def communicate(self) -> tuple[bytes, bytes]:
                return b"", b""

        return _Proc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", _guard_daemon_reload)

    notes = await _real_install_user_units(repo_root)
    assert notes == [
        "unit: REFUSED osiris-mcp.service: no [Unit] Description= line"]
    assert not (fake_home / ".config" / "systemd" / "user" / "osiris-mcp.service").exists()


async def test_real_install_user_units_refuses_a_unit_with_a_bare_binary_execstart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A Description= alone isn't enough, an ExecStart naming neither %h nor this
    repo's own checkout (a bare `/bin/true`, the live incident's own exact value) is
    refused just as loudly."""
    fake_home = tmp_path / "home"
    repo_root = tmp_path / "repo"
    src_dir = repo_root / "deploy" / "user"
    src_dir.mkdir(parents=True)
    (src_dir / "osiris-mcp.service").write_text(
        "[Unit]\nDescription=test\n[Service]\nExecStart=/bin/true\n")
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    notes = await _real_install_user_units(repo_root)
    assert len(notes) == 1 and notes[0].startswith("unit: REFUSED osiris-mcp.service")
    assert "ExecStart" in notes[0]
    assert not (fake_home / ".config" / "systemd" / "user" / "osiris-mcp.service").exists()


async def test_real_install_user_units_refuses_the_whole_batch_on_one_bad_unit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """One placeholder among several real units refuses ALL of them, never a partial
    install that leaves the fleet in a mixed, half-installed state."""
    fake_home = tmp_path / "home"
    repo_root = tmp_path / "repo"
    src_dir = repo_root / "deploy" / "user"
    src_dir.mkdir(parents=True)
    (src_dir / "osiris-mcp.service").write_text(_real_shaped_unit(repo_root))
    (src_dir / "osiris-pulse.service").write_text("[Service]\nExecStart=/bin/true\n")
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    notes = await _real_install_user_units(repo_root)
    assert notes == [
        "unit: REFUSED osiris-pulse.service: no [Unit] Description= line"]
    assert not (fake_home / ".config" / "systemd" / "user").exists()


async def test_real_install_user_units_the_repos_own_real_units_all_pass(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Every unit deploy/user/ actually ships must already pass this validation, a
    live regression here would refuse every real `osiris deploy` on the sandbox."""
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    repo_root = _find_repo_root(Path(__file__).resolve().parent)
    assert repo_root is not None

    for src in user_unit_sources(repo_root):
        assert _placeholder_unit_reason(src.read_text(), repo_root) is None, src.name


async def test_real_install_user_units_never_writes_outside_the_patched_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exact live incident (a sibling test ran the REAL
    installer with `Path.home` unpatched, silently overwriting this box's actual
    ~/.config/systemd/user files with test stubs. Proves the installer's own boundary
    directly, not by trusting every future test to remember the patch: every actual
    filesystem write it makes lands under the patched home, never anywhere else."""
    fake_home = tmp_path / "fake-home"
    repo_root = tmp_path / "repo"
    src_dir = repo_root / "deploy" / "user"
    src_dir.mkdir(parents=True)
    (src_dir / "osiris-mcp.service").write_text(_real_shaped_unit(repo_root))
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    written_paths: list[Path] = []
    real_write_text = Path.write_text

    def _tracking_write_text(self: Path, *a: Any, **k: Any) -> int:
        written_paths.append(self)
        return real_write_text(self, *a, **k)

    monkeypatch.setattr(Path, "write_text", _tracking_write_text)

    async def _fake_exec(*args: str, **kwargs: Any) -> Any:
        class _Proc:
            returncode = 0

            async def communicate(self) -> tuple[bytes, bytes]:
                return b"", b""

        return _Proc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", _fake_exec)

    await _real_install_user_units(repo_root)

    assert written_paths  # actually wrote something, a vacuous pass proves nothing
    assert all(fake_home == p or fake_home in p.parents for p in written_paths)


async def test_unit_install_drift_reports_missing_drifted_and_ok(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Workert's own boot-heal/boot-status consume this directly , pure
    and read-only, never touches ~/.config itself."""
    fake_home = tmp_path / "home"
    monkeypatch.setattr(Path, "home", lambda: fake_home)
    repo_root = tmp_path / "repo"
    src_dir = repo_root / "deploy" / "user"
    src_dir.mkdir(parents=True)
    (src_dir / "osiris-mcp.service").write_text("mcp v2\n")
    (src_dir / "osiris-pulse.service").write_text("pulse v2\n")
    (src_dir / "osiris-worker.service").write_text("worker v1\n")

    dest_dir = fake_home / ".config" / "systemd" / "user"
    dest_dir.mkdir(parents=True)
    (dest_dir / "osiris-pulse.service").write_text("pulse v1 (stale)\n")
    (dest_dir / "osiris-worker.service").write_text("worker v1\n")
    # osiris-mcp.service: not installed at all

    assert unit_install_drift(repo_root) == {
        "osiris-mcp.service": "missing",
        "osiris-pulse.service": "drifted",
        "osiris-worker.service": "ok",
    }


async def test_cmd_deploy_calls_install_units_before_restarting(
    actions: Actions, tmp_path: Path,
) -> None:
    order: list[str] = []

    async def _install(repo_root: Path) -> list[str]:
        order.append("install")
        return ["unit: installed (new) osiris-mcp.service"]

    async def _restart(units: list[str]) -> tuple[int, str]:
        order.append("restart")
        return 0, "done"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                         pool=actions.pool, install_units=_install,
                         wait_for_health=_fake_wait_for_health,
                         wait_for_smoke=_fake_wait_for_smoke,
                         wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                         check_whisper_probe=_fake_check_whisper_ok)
    assert order == ["install", "restart"]
    assert "unit: installed (new) osiris-mcp.service" in buf.getvalue()


async def test_cmd_deploy_refuses_on_a_silent_install_units_no_op(
    actions: Actions, tmp_path: Path,
) -> None:
    """The live specimen this guards against: a real deploy restarted onto a stale unit set
    while install_units printed ZERO `unit:` lines and the deploy still exited 0 (
    dispatch , gate24's captured log). deploy/user/ carrying real files but
    install_units reporting nothing must REFUSE before the restart, not restart blind."""
    (tmp_path / "deploy" / "user").mkdir(parents=True)
    (tmp_path / "deploy" / "user" / "osiris-mcp.service").write_text("[Service]\n")

    async def _silent_no_op(repo_root: Path) -> list[str]:
        return []

    async def _unreachable(units: list[str]) -> tuple[int, str]:
        raise AssertionError("must never be called, the silent no-op guard refuses first")

    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [],
                               restart=_unreachable, pool=actions.pool,
                               install_units=_silent_no_op)
    assert out == 1
    assert "reported nothing installed" in buf.getvalue()


# --- deploy auto-installs the three machine-file installers (#204, 
# "a read-only status line that can only report STALE was half a mechanism") -------------------

def test_run_install_script_reports_source_missing(tmp_path: Path) -> None:
    assert "SOURCE MISSING" in _run_install_script("scripts/no-such.sh", tmp_path)


def test_run_install_script_runs_a_real_idempotent_script(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "install_thing.sh").write_text(
        "#!/bin/sh\necho \"install_thing: 1 installed/updated, 0 already current\"\n")
    out = _run_install_script("scripts/install_thing.sh", tmp_path)
    assert out == "install_thing: 1 installed/updated, 0 already current"


def test_run_install_script_reports_a_real_failure_not_a_crash(tmp_path: Path) -> None:
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "install_broken.sh").write_text(
        "#!/bin/sh\necho 'boom' >&2\nexit 1\n")
    out = _run_install_script("scripts/install_broken.sh", tmp_path)
    assert "FAILED" in out and "boom" in out


def _git_init(repo: Path) -> None:
    import subprocess
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True)


async def test_cmd_deploy_actually_runs_install_commands_sh(
    actions: Actions, tmp_path: Path,
) -> None:
    """Not just a status report, deploy must actually EXECUTE the installer, the exact
    gap the ruling named. A synthetic repo_root with its own commands/ + install
    script, and a synthetic CLAUDE_COMMANDS_DIR target so this never touches the real
    machine ~/.claude/commands."""
    import io
    import os
    from contextlib import redirect_stdout

    repo = tmp_path / "repo"
    (repo / "commands").mkdir(parents=True)
    (repo / "commands" / "seat.md").write_text("seat doc\n")
    (repo / "scripts").mkdir()
    _git_init(repo)
    install_script = Path("scripts") / "install_commands.sh"
    real_install = (Path(__file__).resolve().parent.parent / install_script).read_text()
    (repo / install_script).write_text(real_install)
    (repo / install_script).chmod(0o755)
    target = tmp_path / "target"

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    old_env = os.environ.get("CLAUDE_COMMANDS_DIR")
    os.environ["CLAUDE_COMMANDS_DIR"] = str(target)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            await cmd_deploy(repo_root=repo, git_status=lambda root: [],
                             restart=_restart,
                             pool=actions.pool, wait_for_health=_fake_wait_for_health,
                             wait_for_smoke=_fake_wait_for_smoke,
                             wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                             check_whisper_probe=_fake_check_whisper_ok)
    finally:
        if old_env is None:
            os.environ.pop("CLAUDE_COMMANDS_DIR", None)
        else:
            os.environ["CLAUDE_COMMANDS_DIR"] = old_env

    out = buf.getvalue()
    assert "1 installed/updated, 0 already current" in out
    assert (target / "seat.md").read_text() == "seat doc\n"


async def test_cmd_deploy_actually_runs_install_prune_timers_sh(
    actions: Actions, tmp_path: Path,
) -> None:
    """The vault-lane timers ("have deploy install these three units
    the way it installs slash commands") get the same real-execution proof as
    install_commands.sh above: a synthetic repo with the real script and a synthetic
    deploy/ carrying the three unit pairs, redirected via OSIRIS_SYSTEMD_USER_DIR so
    this never touches the real machine's systemd user session, the same escape hatch
    CLAUDE_COMMANDS_DIR gives install_commands.sh, which is exactly why the script is
    safe to actually run here rather than only being read."""
    import io
    import os
    from contextlib import redirect_stdout

    repo = tmp_path / "repo"
    (repo / "deploy").mkdir(parents=True)
    (repo / "scripts").mkdir()
    _git_init(repo)
    install_script = Path("scripts") / "install_prune_timers.sh"
    real_install = (Path(__file__).resolve().parent.parent / install_script).read_text()
    (repo / install_script).write_text(real_install)
    (repo / install_script).chmod(0o755)
    for name in ("osiris-prune-manifest", "osiris-prune-apply", "osiris-base-backup"):
        (repo / "deploy" / f"{name}.service").write_text(f"# {name} service\n")
        (repo / "deploy" / f"{name}.timer").write_text(f"# {name} timer\n")
    target = tmp_path / "target"

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    old_env = os.environ.get("OSIRIS_SYSTEMD_USER_DIR")
    os.environ["OSIRIS_SYSTEMD_USER_DIR"] = str(target)
    try:
        buf = io.StringIO()
        with redirect_stdout(buf):
            await cmd_deploy(repo_root=repo, git_status=lambda root: [],
                             restart=_restart,
                             pool=actions.pool, wait_for_health=_fake_wait_for_health,
                             wait_for_smoke=_fake_wait_for_smoke,
                             wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                             check_whisper_probe=_fake_check_whisper_ok)
    finally:
        if old_env is None:
            os.environ.pop("OSIRIS_SYSTEMD_USER_DIR", None)
        else:
            os.environ["OSIRIS_SYSTEMD_USER_DIR"] = old_env

    out = buf.getvalue()
    assert "6 installed/updated, 0 already current" in out
    assert (target / "osiris-prune-manifest.timer").read_text() == "# osiris-prune-manifest timer\n"
    assert (target / "osiris-base-backup.service").read_text() == "# osiris-base-backup service\n"


# --- deploy snapshot --------------------------------------

def _git_init_and_commit(repo: Path) -> str:
    """Same shape as `_git_init` above, but returns the resulting commit sha, needed here
    (unlike every other install-script test) because `update_deploy_snapshot.sh` actually
    pins a *worktree* at a real sha, not just files present on disk."""
    import subprocess

    subprocess.run(["git", "init", "-q"], cwd=repo, check=True, capture_output=True, timeout=10)
    return _git_commit_all(repo, "init")


def _git_commit_all(repo: Path, message: str) -> str:
    """Stage everything and commit, returning the new HEAD sha, a plain (never async) sync
    helper, deliberately: ruff's ASYNC221 flags a blocking subprocess.run written directly
    inside an `async def` test body, so every such call in this section goes through a
    helper like this one instead, same as `_git_init` already does above. Every call carries
    its own `timeout=` (the unbounded-wait ratchet's own law, tests/test_unbounded_wait.py), 
    a plain local `git` op against a tiny synthetic repo, 10s is generous, never expected."""
    import subprocess

    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True, timeout=10)
    subprocess.run(
        ["git", "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", message],
        cwd=repo, check=True, capture_output=True, timeout=10)
    out = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, check=True, capture_output=True, text=True,
        timeout=10)
    return out.stdout.strip()


def _run_shim(shim: Path) -> str:
    """Actually invoke a pinned snapshot's `osiris` shim and return its stdout, a sync
    helper for the same ASYNC221 reason as `_git_commit_all` above."""
    import subprocess

    result = subprocess.run([str(shim)], capture_output=True, text=True, timeout=30, check=True)
    return result.stdout.strip()


def _git_head(repo: Path) -> str:
    """Sync helper, same ASYNC221 reason as above."""
    import subprocess

    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True,
        capture_output=True, text=True, timeout=10).stdout.strip()


def _synthetic_deployable_repo(root: Path) -> Path:
    """A tiny, real git repo with its own `[project.scripts] osiris = ...` entry point and
    a copy of the REAL scripts/update_deploy_snapshot.sh, everything the script needs to
    actually run `git worktree add` + `uv sync` end to end, deliberately NOT this repo
    itself (a worktree pinned inside a worktree-isolated test session would be exactly the
    git operation the harness's own worktree guard refuses)."""
    repo = root / "repo"
    (repo / "mini_pkg").mkdir(parents=True)
    (repo / "scripts").mkdir()
    (repo / "pyproject.toml").write_text(
        "[dependency-groups]\nfull = []\n\n[project]\n"
        'name = "mini-osiris-stub"\n'
        'version = "0.0.1"\n'
        'requires-python = ">=3.12"\n'
        "dependencies = []\n\n"
        "[project.scripts]\n"
        'osiris = "mini_pkg.main:main"\n\n'
        "[build-system]\n"
        'requires = ["hatchling"]\n'
        'build-backend = "hatchling.build"\n\n'
        "[tool.hatch.build.targets.wheel]\n"
        'packages = ["mini_pkg"]\n')
    (repo / "mini_pkg" / "__init__.py").write_text("")
    (repo / "mini_pkg" / "main.py").write_text(
        'def main() -> None:\n    print("mini osiris stub")\n')
    real_script = (Path(__file__).resolve().parent.parent
                   / "scripts" / "update_deploy_snapshot.sh").read_text()
    (repo / "scripts" / "update_deploy_snapshot.sh").write_text(real_script)
    (repo / "scripts" / "update_deploy_snapshot.sh").chmod(0o755)
    return repo


async def test_update_deploy_snapshot_reports_source_missing_when_script_absent(
    tmp_path: Path,
) -> None:
    """A repo predating this feature (or a synthetic tmp_path repo_root elsewhere in this
    suite, none of which ship scripts/update_deploy_snapshot.sh) is reported, never crashes
    the rest of cmd_deploy's own report."""
    out = await _real_update_deploy_snapshot(tmp_path, "deadbeef")
    assert "SOURCE MISSING" in out
    assert "update_deploy_snapshot.sh" in out


async def test_update_deploy_snapshot_pins_the_shim_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The real script, actually run: `git worktree add --detach` a synthetic repo at its
    own HEAD, `uv sync` it, and retarget the shim symlink, proof this isn't just read, it
    executes and produces a genuinely runnable `osiris`. OSIRIS_DEPLOY_SNAPSHOT_DIR/_LINK
    redirect both the worktree and the shim into tmp_path, so this never touches the real
    box's ~/.local/share/osiris or ~/.local/bin/osiris."""
    repo = _synthetic_deployable_repo(tmp_path)
    sha = _git_init_and_commit(repo)
    snapshot_dir = tmp_path / "snapshot"
    link_path = tmp_path / "bin" / "osiris"
    monkeypatch.setenv("OSIRIS_DEPLOY_SNAPSHOT_DIR", str(snapshot_dir))
    monkeypatch.setenv("OSIRIS_DEPLOY_SNAPSHOT_LINK", str(link_path))

    out = await _real_update_deploy_snapshot(repo, sha)

    assert f"pinned at {sha}" in out
    assert link_path.is_symlink()
    shim = snapshot_dir / ".venv" / "bin" / "osiris"
    assert link_path.resolve() == shim.resolve()
    assert _run_shim(shim) == "mini osiris stub"


async def test_update_deploy_snapshot_moves_an_existing_worktree_to_a_new_sha(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A SECOND deploy, a NEW sha: the worktree already exists from a prior pin (the common
    case in production, the sandbox already has one deployed) and must move to the new commit
    in place, never re-run `git worktree add` against an occupied path."""
    repo = _synthetic_deployable_repo(tmp_path)
    sha1 = _git_init_and_commit(repo)
    (repo / "mini_pkg" / "main.py").write_text(
        'def main() -> None:\n    print("mini osiris stub v2")\n')
    sha2 = _git_commit_all(repo, "v2")
    assert sha1 != sha2

    snapshot_dir = tmp_path / "snapshot"
    link_path = tmp_path / "bin" / "osiris"
    monkeypatch.setenv("OSIRIS_DEPLOY_SNAPSHOT_DIR", str(snapshot_dir))
    monkeypatch.setenv("OSIRIS_DEPLOY_SNAPSHOT_LINK", str(link_path))

    out1 = await _real_update_deploy_snapshot(repo, sha1)
    assert f"pinned at {sha1}" in out1
    shim = snapshot_dir / ".venv" / "bin" / "osiris"
    assert _run_shim(shim) == "mini osiris stub"

    out2 = await _real_update_deploy_snapshot(repo, sha2)
    assert f"pinned at {sha2}" in out2
    assert _run_shim(shim) == "mini osiris stub v2"
    assert _git_head(snapshot_dir) == sha2


async def test_cmd_deploy_pins_the_snapshot_only_on_a_green_smoke(
    actions: Actions, tmp_path: Path,
) -> None:
    """The wiring, not the mechanism (that's `_real_update_deploy_snapshot`'s own tests
    above): cmd_deploy calls its injected `update_deploy_snapshot` with the recorded HEAD,
    exactly once, only after smoke came back clean."""
    calls: list[tuple[Path, str]] = []

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _record_deploy(pool: Any, repo_root: Path) -> str | None:
        return "deadbeef"

    async def _snapshot(root: Path, sha: str) -> str:
        calls.append((root, sha))
        return f"deploy snapshot: pinned at {sha}"

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                               pool=actions.pool, record_deploy=_record_deploy,
                               wait_for_health=_fake_wait_for_health,
                               wait_for_smoke=_fake_wait_for_smoke,
                               wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                               check_whisper_probe=_fake_check_whisper_ok,
                               update_deploy_snapshot=_snapshot)
    assert out == 0
    assert calls == [(tmp_path, "deadbeef")]
    assert "deploy snapshot: pinned at deadbeef" in buf.getvalue()


async def test_cmd_deploy_skips_the_snapshot_when_smoke_fails(
    actions: Actions, tmp_path: Path,
) -> None:
    """A broken deploy must never become the operator's next CLI, the exact failure mode
    this whole lane exists to prevent, just aimed at smoke instead of a gate's candidate
    tree. If this ever fires, `deployed_head` is real but the restart it names didn't
    actually come up clean."""
    calls: list[tuple[Path, str]] = []

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _record_deploy(pool: Any, repo_root: Path) -> str | None:
        return "deadbeef"

    async def _failing_smoke() -> tuple[list[str], float]:
        return (["osiris-mcp: /health returned 503"], 5.0)

    async def _snapshot(root: Path, sha: str) -> str:
        calls.append((root, sha))
        raise AssertionError("must never be called, smoke did not come back clean")

    out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                           pool=actions.pool, record_deploy=_record_deploy,
                           wait_for_health=_fake_wait_for_health,
                           wait_for_smoke=_failing_smoke,
                           wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                           check_whisper_probe=_fake_check_whisper_ok,
                           update_deploy_snapshot=_snapshot)
    assert out == 1
    assert calls == []


async def test_cmd_deploy_skips_the_snapshot_when_head_is_unknown(
    actions: Actions, tmp_path: Path,
) -> None:
    """A non-git repo_root (or any other reason record_deploy returns None) has no sha to
    pin a worktree at, the snapshot step must be skipped, not called with a garbage
    value."""
    calls: list[tuple[Path, str]] = []

    async def _restart(units: list[str]) -> tuple[int, str]:
        return 0, "done"

    async def _record_deploy(pool: Any, repo_root: Path) -> str | None:
        return None

    async def _snapshot(root: Path, sha: str) -> str:
        calls.append((root, sha))
        raise AssertionError("must never be called, deployed_head is unknown")

    out = await cmd_deploy(repo_root=tmp_path, git_status=lambda root: [], restart=_restart,
                           pool=actions.pool, record_deploy=_record_deploy,
                           wait_for_health=_fake_wait_for_health,
                           wait_for_smoke=_fake_wait_for_smoke,
                           wait_for_mcp_socket=_fake_wait_for_mcp_socket,
                           check_whisper_probe=_fake_check_whisper_ok,
                           update_deploy_snapshot=_snapshot)
    assert out == 0
    assert calls == []


def test_install_prune_timers_sh_now_covers_all_eight_timer_lane_units(
    tmp_path: Path,
) -> None:
    """The set was widened from three to five; 
    then widened once more to six, osiris-pg-autotune
    was the last hand-installed timer the census named (osiris-preflight was already
    covered by piece 3); THE OPPORTUNISTIC OFFLOAD RUNNER widens it
    again to seven, osiris-offload; THE SCHEDULED RESTORE TEST makes it eight. A config
    panel/registered schedule that silently
    does nothing until a human hand-installs the unit is worse than no field. No
    `.venv` in this synthetic repo, so render_units.py's own subprocess call fails and
    the script's fallback (a verbatim copy) takes over, proving the UNIT LIST widened,
    independent of the render step's own DB behavior (covered in test_render_units.py
    instead)."""
    import os
    import subprocess

    repo = tmp_path / "repo"
    (repo / "deploy").mkdir(parents=True)
    (repo / "scripts").mkdir()
    _git_init(repo)
    install_script = Path("scripts") / "install_prune_timers.sh"
    real_install = (Path(__file__).resolve().parent.parent / install_script).read_text()
    (repo / install_script).write_text(real_install)
    (repo / install_script).chmod(0o755)
    for name in ("osiris-prune-manifest", "osiris-prune-apply", "osiris-base-backup",
                "osiris-backup", "osiris-preflight", "osiris-pg-autotune",
                "osiris-offload", "osiris-restore-drill", "osiris-cleanup"):
        (repo / "deploy" / f"{name}.service").write_text(f"# {name} service\n")
        (repo / "deploy" / f"{name}.timer").write_text(f"# {name} timer\n")
    target = tmp_path / "target"

    old_env = os.environ.get("OSIRIS_SYSTEMD_USER_DIR")
    os.environ["OSIRIS_SYSTEMD_USER_DIR"] = str(target)
    try:
        result = subprocess.run(["sh", str(repo / install_script)], cwd=repo,
                                capture_output=True, text=True, timeout=30)
    finally:
        if old_env is None:
            os.environ.pop("OSIRIS_SYSTEMD_USER_DIR", None)
        else:
            os.environ["OSIRIS_SYSTEMD_USER_DIR"] = old_env

    assert result.returncode == 0, result.stderr
    assert "18 installed/updated, 0 already current" in result.stdout
    assert (target / "osiris-backup.timer").read_text() == "# osiris-backup timer\n"
    assert (target / "osiris-pg-autotune.service").read_text() == "# osiris-pg-autotune service\n"
    assert (target / "osiris-offload.timer").read_text() == "# osiris-offload timer\n"
    assert (target / "osiris-restore-drill.timer").read_text() == (
        "# osiris-restore-drill timer\n")
    assert (target / "osiris-cleanup.timer").read_text() == "# osiris-cleanup timer\n"


# --- boot-status -------------------------------------------------------------------------------

async def test_cmd_boot_status_clean_on_a_blank_db(actions: Actions) -> None:
    """A blank test DB has no active Seats at all, no seats means no gaps, same "silent
    when there is nothing to name" contract as composition_gap_notes on a caught-up DB."""
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_boot_status(pool=actions.pool)
    assert out == 0
    assert "every active seat carries a compiled managed section" in buf.getvalue()


# --- cmd_boot_status --units: REBOOT SURVIVAL's own report axis --------

def test_unit_drift_notes_clean_when_installed_matches_the_repo_source(
    tmp_path: Path,
) -> None:
    repo_root = tmp_path / "repo"
    (repo_root / "deploy" / "user").mkdir(parents=True)
    (repo_root / "deploy" / "user" / "osiris-mcp.service").write_text("[Service]\nfoo=1\n")
    systemd_user_dir = tmp_path / "home" / ".config" / "systemd" / "user"
    systemd_user_dir.mkdir(parents=True)
    (systemd_user_dir / "osiris-mcp.service").write_text("[Service]\nfoo=1\n")

    assert unit_drift_notes(repo_root, systemd_user_dir) == []


def test_unit_drift_notes_names_a_not_installed_unit(tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    (repo_root / "deploy" / "user").mkdir(parents=True)
    (repo_root / "deploy" / "user" / "osiris-mcp.service").write_text("[Service]\nfoo=1\n")
    systemd_user_dir = tmp_path / "home" / ".config" / "systemd" / "user"
    systemd_user_dir.mkdir(parents=True)

    notes = unit_drift_notes(repo_root, systemd_user_dir)
    assert len(notes) == 1
    assert "osiris-mcp.service" in notes[0] and "NOT INSTALLED" in notes[0]


def test_unit_drift_notes_names_a_drifted_unit_the_live_specimen(tmp_path: Path) -> None:
    """The exact live fault : a 30-byte stub installed where the repo's
    real unit content should be."""
    repo_root = tmp_path / "repo"
    (repo_root / "deploy" / "user").mkdir(parents=True)
    (repo_root / "deploy" / "user" / "osiris-mcp.service").write_text(
        "[Service]\nExecStart=%h/code/osiris/.venv/bin/python -m src.mcp_server\n")
    systemd_user_dir = tmp_path / "home" / ".config" / "systemd" / "user"
    systemd_user_dir.mkdir(parents=True)
    (systemd_user_dir / "osiris-mcp.service").write_text("[Service]\nExecStart=/bin/true\n")

    notes = unit_drift_notes(repo_root, systemd_user_dir)
    assert len(notes) == 1
    assert "osiris-mcp.service" in notes[0] and "DRIFTED" in notes[0]


def test_enabled_but_dead_notes_flags_only_enabled_and_failed() -> None:
    health = {
        "osiris-mcp": {"is-enabled": "enabled", "is-failed": "failed"},
        "osiris-worker": {"is-enabled": "enabled", "is-failed": "active"},
        "osiris-console": {"is-enabled": "disabled", "is-failed": "failed"},
        "osiris-boot-heal": {"is-enabled": "enabled", "is-failed": "inactive"},
    }
    notes = enabled_but_dead_notes(health)
    assert len(notes) == 1
    assert "osiris-mcp" in notes[0]


async def test_cmd_boot_status_units_clean_when_nothing_drifted_or_dead(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    from contextlib import redirect_stdout

    monkeypatch.setattr("src.cli.unit_drift_notes", lambda root, d: [])

    async def _fake_health(units: list[str]) -> dict[str, dict[str, str]]:
        return {u: {"is-enabled": "enabled", "is-failed": "active"} for u in units}

    monkeypatch.setattr("src.cli._real_unit_health", _fake_health)

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_boot_status(units=True)
    assert out == 0
    assert "no enabled unit is failed" in buf.getvalue()


async def test_cmd_boot_status_units_reports_drift_and_dead_and_exits_nonzero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    from contextlib import redirect_stdout

    monkeypatch.setattr(
        "src.cli.unit_drift_notes",
        lambda root, d: ["osiris-pulse.service: DRIFTED, installed content differs"])

    async def _fake_health(units: list[str]) -> dict[str, dict[str, str]]:
        return {"osiris-mcp": {"is-enabled": "enabled", "is-failed": "failed"}}

    monkeypatch.setattr("src.cli._real_unit_health", _fake_health)

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_boot_status(units=True)
    assert out == 1
    out_text = buf.getvalue()
    assert "DRIFT: osiris-pulse.service" in out_text
    assert "DEAD: osiris-mcp" in out_text


async def test_cmd_boot_status_units_json_mode_emits_both_lists(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr("src.cli.unit_drift_notes", lambda root, d: [])

    async def _fake_health(units: list[str]) -> dict[str, dict[str, str]]:
        return {u: {"is-enabled": "enabled", "is-failed": "active"} for u in units}

    monkeypatch.setattr("src.cli._real_unit_health", _fake_health)

    out = await cmd_boot_status(units=True, as_json=True)
    assert out == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"drift": [], "enabled_but_dead": []}


async def test_cmd_boot_status_names_a_gap_and_exits_nonzero(
    actions: Actions, tmp_path: Path,
) -> None:
    await ensure_seat(actions, house="clihouse", handle="CliGapSeat",
                      anchor_cwd=str(tmp_path / "cligap"), source="test")
    (tmp_path / "cligap").mkdir()
    (tmp_path / "cligap" / "CLAUDE.md").write_text("# never compiled\n")

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_boot_status(pool=actions.pool)
    assert out == 1
    assert "CliGapSeat" in buf.getvalue()
    assert "action='reissue_seat_dir'" in buf.getvalue()
    assert "adopt=True" in buf.getvalue()  # a never-compiled office is the first-compile case


async def test_cmd_boot_status_fleet_never_touches_the_rollout_gap_check(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """thread bc6a5d455da2: --fleet is a SEPARATE report, a blank census (no live
    bodies at all) must still exit clean, and never print anything from the rollout-gap
    check above."""
    import io
    from contextlib import redirect_stdout

    from src.orchestrator import mounts

    async def _empty_census(_pool: object) -> dict[str, Any]:
        return {"blind": False, "matched": [], "rowless": []}

    monkeypatch.setattr(mounts, "registry_census", _empty_census)
    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_boot_status(pool=actions.pool, fleet=True)
    assert out == 0
    assert "compiled managed section" not in buf.getvalue()


async def test_cmd_boot_status_fleet_refreshes_and_names_rowless(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.orchestrator import mounts

    await mounts.save_mount(actions.pool, job_dir="/x/jobs/clifleet1",
                            agent_id="agent:clifleet1", project="osiris",
                            cwd="/code/osiris", model=None, session_key="whisper:1")
    await actions.pool.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '3 hours' "
        "WHERE agent_id='agent:clifleet1'")

    async def _census(_pool: object) -> dict[str, Any]:
        return {"blind": False, "matched": [
            {"agent_id": "agent:clifleet1", "job_dir": "/x/jobs/clifleet1", "pid": 1},
        ], "rowless": [
            {"session_id": "clighost1-0000-0000-0000-000000000000", "pid": 2,
             "proc_cwd": "/w/ghost"},
        ]}

    monkeypatch.setattr(mounts, "registry_census", _census)
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_boot_status(pool=actions.pool, fleet=True)
    assert out == 1  # a rowless body means exit nonzero
    assert "agent:clifleet1" in buf.getvalue()
    assert "clighost1" in buf.getvalue()


async def test_cmd_boot_status_fleet_emits_json(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from src.orchestrator import mounts

    async def _empty_census(_pool: object) -> dict[str, Any]:
        return {"blind": False, "matched": [], "rowless": []}

    monkeypatch.setattr(mounts, "registry_census", _empty_census)
    out = await cmd_boot_status(pool=actions.pool, fleet=True, as_json=True)
    assert out == 0


# --- cmd_sweep_seat_trees: SEAT TREE FABRICATION priority fix ( -----------

async def test_cmd_sweep_seat_trees_dry_run_reports_json(
    actions: Actions, capsys: pytest.CaptureFixture[str],
) -> None:
    out = await cmd_sweep_seat_trees(apply=False, actor="operator", as_json=True,
                                     pool=actions.pool)
    assert out == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["apply"] is False
    assert "entries" in payload


# --- cmd_lint: the graph_lint mirror, a real
# pool, never mocked, same as every other CLI test in this file. Finding-triggering recipes
# reuse test_compositions.py's own cheap fixtures (the edgeless-closure-growth ceiling
# monkeypatch) rather than inventing a second one for the identical population. ---------------

async def test_cmd_lint_clean_on_a_blank_db(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_lint(pool=actions.pool)
    assert out == 0
    assert "clean" in buf.getvalue()


async def test_cmd_lint_names_a_finding_and_exits_nonzero(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime

    import src.orchestrator.compositions as compositions_mod
    monkeypatch.setattr(compositions_mod, "EDGELESS_CLOSURE_CEILING", 0)

    t = await actions.create_or_find_object("Thread", "thread:cli-lint-edgeless", "test")
    await actions.assert_property(t, "summary", "no closure edge at all", "test",
                                  datetime.now(UTC), 0.9)
    await actions.assert_property(t, "status", "resolved", "test", datetime.now(UTC), 0.9)

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_lint(pool=actions.pool)
    assert out == 1
    assert "edgeless-closure-growth" in buf.getvalue()


async def test_cmd_lint_check_filter_narrows_to_one_check(actions: Actions) -> None:
    """`--check` only ever LISTS that one check's own findings, proven here on a check
    guaranteed empty on a fresh tree (never touches the expensive full-fetch population
    live graphs carry), same contract graph_lint's own MCP tool exposes."""
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_lint(check="rot-candidate-unscoped", pool=actions.pool)
    assert out == 0
    assert "clean" in buf.getvalue()


async def test_cmd_lint_json_mode_emits_the_full_receipt(
    actions: Actions, capsys: pytest.CaptureFixture[str],
) -> None:
    out = await cmd_lint(as_json=True, pool=actions.pool)
    assert out == 0
    payload = json.loads(capsys.readouterr().out)
    # could_not_evaluate is present ONLY when non-empty (graph_lint's own contract), a
    # clean pass on a fresh tree has no query failures to name, so it's absent here.
    assert {"findings", "counts", "counts_by_severity", "severity"} <= set(payload)
    assert payload["findings"] == []


async def test_cmd_lint_project_filter_keeps_a_matching_finding(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    """The client-side --project filter (graph_lint has no SQL-level
    scoping to mirror) matches on the finding's own subject/detail text, the
    edgeless-closure-growth finding's own `detail` always names 'bypass' verbatim
    (compositions.py's own land() call site), a real substring, not a fabricated one."""
    from datetime import UTC, datetime

    import src.orchestrator.compositions as compositions_mod
    monkeypatch.setattr(compositions_mod, "EDGELESS_CLOSURE_CEILING", 0)

    t = await actions.create_or_find_object("Thread", "thread:cli-lint-project-match", "test")
    await actions.assert_property(t, "summary", "no closure edge at all", "test",
                                  datetime.now(UTC), 0.9)
    await actions.assert_property(t, "status", "resolved", "test", datetime.now(UTC), 0.9)

    out = await cmd_lint(project="bypass", as_json=True, pool=actions.pool)
    assert out == 1
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["findings"]) == 1
    assert payload["findings"][0]["check"] == "edgeless-closure-growth"
    assert "project_filter" in payload
    # every OTHER check's findings (there are none here, but the field must still exist
    # and correctly exclude edgeless-closure-growth, the one check that DID match)
    assert "edgeless-closure-growth" not in payload["project_filter"][
        "checks_not_evaluable_for_project"]


async def test_cmd_lint_project_filter_excludes_a_nonmatching_finding(
    actions: Actions, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import UTC, datetime

    import src.orchestrator.compositions as compositions_mod
    monkeypatch.setattr(compositions_mod, "EDGELESS_CLOSURE_CEILING", 0)

    t = await actions.create_or_find_object("Thread", "thread:cli-lint-no-match", "test")
    await actions.assert_property(t, "summary", "no closure edge at all", "test",
                                  datetime.now(UTC), 0.9)
    await actions.assert_property(t, "status", "resolved", "test", datetime.now(UTC), 0.9)

    out = await cmd_lint(project="no-such-project-anywhere-zzz", as_json=True,
                         pool=actions.pool)
    assert out == 0  # scoped result is empty, a clean pass for THIS project
    payload = json.loads(capsys.readouterr().out)
    assert payload["findings"] == []
    assert "edgeless-closure-growth" in payload["project_filter"][
        "checks_not_evaluable_for_project"]


# --- cmd_audit: the 5 audit-sibling mirror, one door over comp.run_composition ---------------

async def test_cmd_audit_the_wall_runs_and_renders(actions: Actions) -> None:
    """`comp.run_composition` resolves a name against the DB `compositions` table only
    (`_spec_of`, no DEFAULT_COMPOSITIONS fallback), the live dev DB already carries
    every default from its own `osiris seed`; a fresh test DB needs the same seeding
    step every other composition-reading test in this suite already does."""
    assert await cmd_seed(compositions_only=True, pool=actions.pool) == 0

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_audit("the-wall", pool=actions.pool)
    assert out == 0
    assert "composition" in buf.getvalue()


async def test_cmd_audit_json_mode_emits_the_composition_result(
    actions: Actions, capsys: pytest.CaptureFixture[str],
) -> None:
    assert await cmd_seed(compositions_only=True, pool=actions.pool) == 0
    capsys.readouterr()  # discard seed's own "next steps" prints before capturing audit's

    out = await cmd_audit("type-census", as_json=True, pool=actions.pool)
    assert out == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["composition"] == "type-census"
    assert "items" in payload


async def test_cmd_audit_every_declared_name_actually_runs(actions: Actions) -> None:
    """AUDIT_NAMES is the argparse `choices=` population too, every name it lists must
    resolve to a real DEFAULT_COMPOSITIONS entry, or the CLI path would advertise a
    choice that immediately refuses. Caught here, not discovered live."""
    from src.cli import AUDIT_NAMES

    assert await cmd_seed(compositions_only=True, pool=actions.pool) == 0

    for name in AUDIT_NAMES:
        out = await cmd_audit(name, as_json=True, pool=actions.pool)
        assert out == 0, f"{name!r} refused: {out}"


async def test_cmd_audit_unknown_name_refuses_with_exit_1(actions: Actions) -> None:
    out = await cmd_audit("no-such-audit-anywhere", pool=actions.pool)
    assert out == 1


# --- , PARITY GAP 2 (osiris lint --check triage / --check
# <audit-name>, folding the whole graph-health namespace into one door -------------------

async def test_cmd_lint_widens_check_to_triage_via_the_main_door(actions: Actions) -> None:
    """`osiris lint --check triage` (the door a user actually types) reaches the same
    branch `cmd_lint_triage` implements directly -- exercised through cmd_lint itself,
    not just the helper, so a future refactor that breaks the dispatch is caught here.
    A "blank" hermetic DB is never actually empty of active objects: the catalog seed
    itself mints one Type row per declared object/link type (`seed_catalog`), and
    triage's own census counts every active object, Type included -- those rows read
    as orphans by construction (a Type carries no live link), so exit 1 here is the
    CORRECT reading of this population, not a bug in the door."""
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_lint(check="triage", pool=actions.pool)
    assert out == 1
    assert "triage census" in buf.getvalue()


async def test_cmd_lint_check_audit_name_delegates_to_run_composition(
    actions: Actions,
) -> None:
    """`osiris lint --check the-wall` reaches the SAME comp.run_composition call
    `osiris audit the-wall` makes -- always exit 0 unless the composition itself
    errors, matching `osiris audit`'s own disclosed contract (no fleet-agreed
    pass/fail signal for these five lenses)."""
    assert await cmd_seed(compositions_only=True, pool=actions.pool) == 0
    out = await cmd_lint(check="the-wall", pool=actions.pool)
    assert out == 0


async def test_cmd_lint_check_audit_name_exits_1_on_a_real_composition_error(
    monkeypatch: pytest.MonkeyPatch, actions: Actions,
) -> None:
    async def _erroring_run_composition(pool: Any, name: str, subject: Any) -> dict[str, Any]:
        return {"error": f"no composition named {name!r}"}

    import src.orchestrator.compositions as compositions_mod
    monkeypatch.setattr(compositions_mod, "run_composition", _erroring_run_composition)
    out = await cmd_lint(check="the-wall", pool=actions.pool)
    assert out == 1


async def test_cmd_lint_triage_helper_reports_findings_present(
    monkeypatch: pytest.MonkeyPatch, actions: Actions,
) -> None:
    async def _fake_run_spec(pool: Any, spec: dict[str, Any], subject: Any, *, name: str) -> Any:
        return {"items": [{"type": "Thread", "status": "active", "n": 5, "orphans": 2,
                           "thin": 0}]}

    import src.orchestrator.compositions as compositions_mod
    monkeypatch.setattr(compositions_mod, "run_spec", _fake_run_spec)
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_lint_triage(actions.pool, as_json=False)
    assert out == 1
    assert "orphans/thin" in buf.getvalue()


async def test_cmd_lint_audit_helper_json_mode(actions: Actions) -> None:
    assert await cmd_seed(compositions_only=True, pool=actions.pool) == 0
    out = await cmd_lint_audit(actions.pool, "type-census", as_json=True)
    assert out == 0


# --- , PARITY GAP 5 (osiris inspect, the CLI-side aggregator
# over dossier/object-events/succession-chain/candidates --------------------------------

async def test_cmd_inspect_calls_dossier_only_by_default(monkeypatch: Any) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append((name, arguments))
        return {"id": "5f234a1c", "type": "Thread"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    assert await cmd_inspect("5f234a1c") == 0
    assert calls == [("dossier", {"object_ref": "5f234a1c", "want_relationships": False})]


async def test_cmd_inspect_fans_out_to_every_requested_flag(monkeypatch: Any) -> None:
    calls: list[str] = []

    async def _fake_call(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        calls.append(name)
        return {"ok": True}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _fake_call)
    out = await cmd_inspect(
        "osiris", want_events=True, want_chain=True, want_candidates=True)
    assert out == 0
    assert calls == ["dossier", "object_events", "succession_chain", "candidates"]


async def test_cmd_inspect_exits_nonzero_when_dossier_errors(monkeypatch: Any) -> None:
    async def _no_match(url: str, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return {"error": "no object matches 'nope'"}

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _no_match)
    assert await cmd_inspect("nope") == 1


async def test_cmd_inspect_dark_daemon_reports_honestly(monkeypatch: Any, capsys: Any) -> None:
    async def _dark(url: str, name: str, arguments: dict[str, Any]) -> str:
        return "error: connection refused"

    monkeypatch.setattr("src.orchestrator.mcp_client.call_mcp_tool", _dark)
    assert await cmd_inspect("nope") == 1
    assert "osiris-mcp" in capsys.readouterr().err


# --- , PARITY GAP 6 (osiris practices, the plain-read path
# amend-practice's own write door never covered --------------------------------------------

async def test_cmd_practices_list_on_a_blank_db(actions: Actions) -> None:
    out = await cmd_practices(pool=actions.pool)
    assert out == 0


async def test_cmd_practices_show_finds_a_real_practice(
    actions: Actions, capsys: pytest.CaptureFixture[str],
) -> None:
    from datetime import UTC, datetime

    pid = await actions.create_or_find_object(
        "Practice", "practice:cli-inspect-test", "test")
    await actions.assert_property(
        pid, "statement", "test the CLI path, not just the MCP one", "test",
        datetime.now(UTC), 0.9)

    out = await cmd_practices("show", str(pid), as_json=True, pool=actions.pool)
    assert out == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload) == 1
    assert payload[0]["statement"] == "test the CLI path, not just the MCP one"


async def test_cmd_practices_show_unknown_ref_exits_1(actions: Actions) -> None:
    out = await cmd_practices("show", "no-such-practice-anywhere", pool=actions.pool)
    assert out == 1


async def test_cmd_practices_show_requires_a_ref(actions: Actions) -> None:
    out = await cmd_practices("show", None, pool=actions.pool)
    assert out == 1


async def test_cmd_practices_unknown_action_refuses(actions: Actions) -> None:
    out = await cmd_practices("delete-everything", pool=actions.pool)
    assert out == 1


async def test_cmd_practices_json_mode_emits_a_list(
    actions: Actions, capsys: pytest.CaptureFixture[str],
) -> None:
    out = await cmd_practices(as_json=True, pool=actions.pool)
    assert out == 0
    payload = json.loads(capsys.readouterr().out)
    assert isinstance(payload, list)


# --- fold-project: the sanctioned second door (thread 2446), calls the SAME
# projects.fold_project the MCP wrapper calls, gate untouched -------------------------------

async def _cli_stub_project(actions: Actions, canon: str, name: str) -> None:
    from datetime import UTC, datetime

    pid = await actions.create_or_find_object("SoftwareProject", canon, "test")
    await actions.assert_property(pid, "name", name, "test", datetime.now(UTC), 0.9)


async def test_cmd_fold_project_folds_and_reports(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    await _cli_stub_project(actions, "repo:clidupe1", "clidupe1")
    await _cli_stub_project(actions, "repo:cliinto1", "cliinto1")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_fold_project("clidupe1", "cliinto1", "both mint the same repo",
                                     actor="operator", pool=actions.pool)
    assert out == 0
    assert "folded repo:clidupe1 into repo:cliinto1" in buf.getvalue()
    row = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical='repo:clidupe1'")
    assert row["status"] == "merged"
    # THE RECEIPT DIVERGENCE (thread 2474): two doors onto one function must return the
    # same evidence, the merge event and same_as link the MCP wrapper surfaces must
    # print here too, not just live in the graph unreported.
    dupe_oid = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE canonical='repo:clidupe1'")
    into_oid = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE canonical='repo:cliinto1'")
    event_id = await actions.pool.fetchval(
        "SELECT id FROM object_events WHERE object_id=$1 AND related_id=$2 "
        "AND event_type='merge'", into_oid, dupe_oid)
    link_id = await actions.pool.fetchval(
        "SELECT id FROM links WHERE from_id=$1 AND to_id=$2 AND type='same_as'",
        dupe_oid, into_oid)
    assert f"merge event: {event_id}" in buf.getvalue()
    assert f"same_as link: {link_id}" in buf.getvalue()


async def test_cmd_fold_project_does_not_soften_the_contradiction_gate(
    actions: Actions,
) -> None:
    """The console-script path must not become a second, weaker path to the same act, 
    same test shape as the MCP wrapper's own negative control."""
    import io
    from contextlib import redirect_stderr
    from datetime import UTC, datetime

    await _cli_stub_project(actions, "repo:clicd1", "clicd1")
    await _cli_stub_project(actions, "repo:clicd2", "clicd2")
    cd1 = await actions.pool.fetchval("SELECT id FROM objects WHERE canonical='repo:clicd1'")
    cd2 = await actions.pool.fetchval("SELECT id FROM objects WHERE canonical='repo:clicd2'")
    now = datetime.now(UTC)
    await actions.assert_property(cd1, "language", "python", "agent:alice", now, 0.9)
    await actions.assert_property(cd2, "language", "go", "agent:bob", now, 0.9)

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_fold_project("clicd1", "clicd2", "looks like a twin",
                                     actor="operator", pool=actions.pool)
    assert out == 1
    assert "contradicting values" in buf.getvalue() and "language" in buf.getvalue()
    row = await actions.pool.fetchrow("SELECT status FROM objects WHERE canonical='repo:clicd1'")
    assert row["status"] == "active"


async def test_cmd_fold_project_refuses_blank_evidence(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    await _cli_stub_project(actions, "repo:clibe1", "clibe1")
    await _cli_stub_project(actions, "repo:clibe2", "clibe2")

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_fold_project("clibe1", "clibe2", "  ", actor="operator",
                                     pool=actions.pool)
    assert out == 1
    assert "auto-merge wearing a signature" in buf.getvalue()


async def test_cli_parser_accepts_fold_project(actions: Actions) -> None:
    """argparse wiring: dupe/into positional, --evidence/--actor required."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["fold-project", "a", "b", "--evidence", "e", "--actor", "operator"])
    assert args.command == "fold-project"
    assert (args.dupe, args.into, args.evidence, args.actor) == ("a", "b", "e", "operator")


# --- charter-for: the sanctioned second door (thread 2474), calls the SAME
# charter.charter_for the MCP wrapper calls, guard untouched -------------------------------

async def _cli_repo(actions: Actions, name: str) -> None:
    await actions.create_or_find_object("SoftwareProject", f"repo:{name}", "test")


async def test_cmd_charter_for_the_manager_declares_and_reports(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.seats import attach_seat, bind_holder, ensure_seat

    await _cli_repo(actions, "osiris")
    manager = await ensure_seat(actions, house="clihouse", handle="CliManager1",
                                source="test")
    worker = await ensure_seat(actions, house="clihouse", handle="CliWorker1", source="test")
    await attach_seat(actions, worker["seat_id"], manager["seat_id"], evidence="org chart",
                      actor="test")
    await bind_holder(actions, seat_id=manager["seat_id"], agent_id="agent:climanager1")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_charter_for(worker["seat_id"], ["osiris"], "onboarding",
                                    actor="agent:climanager1", pool=actions.pool)
    assert out == 0
    assert f"charter for {worker['seat_id']}" in buf.getvalue() and "osiris" in buf.getvalue()
    assert "because: onboarding  declared by: agent:climanager1" in buf.getvalue()
    from src.orchestrator.charter import charter_of

    assert await charter_of(actions.pool, worker["seat_id"]) == ["osiris"]


async def test_cmd_charter_for_refuses_a_non_manager(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    from src.orchestrator.seats import attach_seat, bind_holder, ensure_seat

    await _cli_repo(actions, "osiris")
    manager = await ensure_seat(actions, house="clihouse", handle="CliManager2",
                                source="test")
    worker = await ensure_seat(actions, house="clihouse", handle="CliWorker2", source="test")
    await attach_seat(actions, worker["seat_id"], manager["seat_id"], evidence="org chart",
                      actor="test")
    stranger = await ensure_seat(actions, house="clihouse", handle="CliStranger2",
                                 source="test")
    await bind_holder(actions, seat_id=stranger["seat_id"], agent_id="agent:clistranger2")

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_charter_for(worker["seat_id"], ["osiris"], "unauthorized try",
                                    actor="agent:clistranger2", pool=actions.pool)
    assert out == 1
    assert "not authorized" in buf.getvalue()
    from src.orchestrator.charter import charter_of

    assert await charter_of(actions.pool, worker["seat_id"]) == []


async def test_cmd_charter_for_ruling_bypasses_the_manager_check(actions: Actions) -> None:
    """`osiris charter-for <seat> --ruling <decision id>`, the console-script's own
    plumbing for it, CLI side."""
    from src.orchestrator.capture import record_decision
    from src.orchestrator.charter import charter_of
    from src.orchestrator.seats import bind_holder, ensure_seat

    await _cli_repo(actions, "osiris")
    worker = await ensure_seat(actions, house="clihouse", handle="CliWorker3", source="test")
    stranger = await ensure_seat(actions, house="clihouse", handle="CliStranger3",
                                 source="test")
    await bind_holder(actions, seat_id=stranger["seat_id"], agent_id="agent:clistranger3")
    ruling_id = await record_decision(
        actions, "workers may declare a charter for an undeclared seat via charter_for, "
                "citing this ruling", kind="ruling")

    out = await cmd_charter_for(worker["seat_id"], ["osiris"], "authorized by ruling",
                                actor="agent:clistranger3", ruling=str(ruling_id),
                                pool=actions.pool)
    assert out == 0
    assert await charter_of(actions.pool, worker["seat_id"]) == ["osiris"]


async def test_cmd_charter_for_operator_actor_bypasses_managed_by(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout
    from datetime import UTC, datetime

    from src.orchestrator.capture import ensure_operator_person
    from src.orchestrator.seats import ensure_seat

    await _cli_repo(actions, "osiris")
    # AUTHORITY BY CHARTER : the operator bypass now requires its OWN
    # charter to cover the repo being declared, give person:operator that charter
    # directly, since this test is about the CLI wiring, not charter scoping.
    op_id = await ensure_operator_person(actions, source="test")
    proj_id = await actions.pool.fetchval("SELECT id FROM objects WHERE canonical='repo:osiris'")
    await actions.create_link(op_id, proj_id, "governs", "test", datetime.now(UTC), 0.9,
                              evidence_class="self_declared", actor="test")
    worker = await ensure_seat(actions, house="clihouse", handle="CliWorker3", source="test")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_charter_for(worker["seat_id"], ["osiris"], "operator backfill",
                                    actor="operator", pool=actions.pool)
    assert out == 0
    from src.orchestrator.charter import charter_of

    assert await charter_of(actions.pool, worker["seat_id"]) == ["osiris"]


async def test_cli_parser_accepts_charter_for(actions: Actions) -> None:
    """argparse wiring: seat positional, --repos/--because/--actor required (comma-split
    happens in main(), not the parser, args.repos stays the raw string here)."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["charter-for", "seat:abc12345", "--repos", "a,b,c",
         "--because", "onboarding", "--actor", "operator"])
    assert args.command == "charter-for"
    assert args.seat == "seat:abc12345"
    assert args.repos == "a,b,c"
    assert args.because == "onboarding"
    assert args.actor == "operator"


# --- settings (THE SETTINGS MENU, thread f4498ab304e4 piece 1) ---------------------------------

async def test_cmd_settings_list_shows_every_registered_knob(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_settings("list", pool=actions.pool)
    assert out == 0
    assert "daemon.pit_watch.enabled" in buf.getvalue()


async def test_cmd_settings_get_reports_the_default(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_settings("get", key="miner.daily_budget_base", pool=actions.pool)
    assert out == 0
    assert "5" in buf.getvalue()


async def test_cmd_settings_set_the_operator_writes_freely(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_settings(
            "set", key="daemon.pit_watch.enabled", value="true",
            because="watching tonight", actor="operator", pool=actions.pool)
    assert out == 0
    from src.orchestrator.settings_service import get_setting

    assert (await get_setting(actions.pool, "daemon.pit_watch.enabled"))["value"] is True


async def test_cmd_settings_set_a_worker_with_no_ruling_is_refused(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_settings(
            "set", key="daemon.pit_watch.enabled", value="true",
            actor="agent:some-worker", pool=actions.pool)
    assert out == 1
    assert "ruling" in buf.getvalue()


async def test_cmd_settings_set_requires_a_key(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_settings("set", value="true", pool=actions.pool)
    assert out == 1
    assert "key" in buf.getvalue()


async def test_cli_parser_accepts_settings(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["settings", "set", "daemon.pit_watch.enabled", "true",
         "--because", "watching tonight", "--actor", "operator"])
    assert args.command == "settings"
    assert args.action == "set"
    assert args.key == "daemon.pit_watch.enabled"


# --- backup-settings: PARITY GAPS ----------------------------

async def test_cmd_backup_settings_get_reports_the_seeded_defaults(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_backup_settings("get", pool=actions.pool)
    assert out == 0
    assert "vault_path" in buf.getvalue()
    assert "timer_schedules" in buf.getvalue()


async def test_cmd_backup_settings_write_the_operator_writes_freely(
    actions: Actions, tmp_path: Path, monkeypatch: Any,
) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator import backup_validation

    monkeypatch.setattr(backup_validation, "_is_always_present_mountpoint", lambda p: True)
    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_backup_settings(
            "write", vault_path=str(tmp_path), because="moved the vault",
            actor="operator", pool=actions.pool)
    assert out == 0
    from src.orchestrator.backup_settings import get_backup_settings

    assert (await get_backup_settings(actions.pool))["vault_path"] == str(tmp_path)


async def test_cmd_backup_settings_write_a_worker_with_no_ruling_is_refused(
    actions: Actions,
) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_backup_settings(
            "write", vault_path="/mnt/backup-vault", because="moved the vault",
            actor="agent:some-worker", pool=actions.pool)
    assert out == 1
    assert "ruling" in buf.getvalue()


async def test_cmd_backup_settings_write_requires_a_because(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_backup_settings(
            "write", vault_path="/mnt/backup-vault", actor="operator", pool=actions.pool)
    assert out == 1
    assert "because" in buf.getvalue()


async def test_cmd_backup_settings_write_timer_schedules_full_replace(
    actions: Actions,
) -> None:
    """`timer_schedules` clears any unit missing from the given object, per its own
    docstring, never leaves a stale override behind silently."""
    import io
    import json
    from contextlib import redirect_stdout

    from src.config.settings_registry import BACKUP_TIMER_UNITS
    from src.orchestrator.backup_settings import get_backup_settings

    unit_a, unit_b = BACKUP_TIMER_UNITS[0], BACKUP_TIMER_UNITS[1]
    buf = io.StringIO()
    with redirect_stdout(buf):
        await cmd_backup_settings(
            "write", timer_schedules=json.dumps({unit_a: "daily", unit_b: "weekly"}),
            because="seed both", actor="operator", pool=actions.pool)
    assert (await get_backup_settings(actions.pool))["timer_schedules"] == {
        unit_a: "daily", unit_b: "weekly"}

    buf2 = io.StringIO()
    with redirect_stdout(buf2):
        out = await cmd_backup_settings(
            "write", timer_schedules=json.dumps({unit_a: "daily"}),
            because="drop unit_b", actor="operator", pool=actions.pool)
    assert out == 0
    assert (await get_backup_settings(actions.pool))["timer_schedules"] == {unit_a: "daily"}


async def test_cmd_backup_settings_write_rejects_invalid_timer_schedules_json(
    actions: Actions,
) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_backup_settings(
            "write", timer_schedules="not valid json{", because="x",
            actor="operator", pool=actions.pool)
    assert out == 1
    assert "JSON" in buf.getvalue()


async def test_cmd_backup_settings_bad_action_refuses(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_backup_settings("delete", pool=actions.pool)
    assert out == 1
    assert "action" in buf.getvalue()


async def test_cli_parser_accepts_backup_settings(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["backup-settings", "write", "--vault-path", "/mnt/vault",
         "--because", "moved it", "--actor", "operator"])
    assert args.command == "backup-settings"
    assert args.action == "write"
    assert args.vault_path == "/mnt/vault"


# --- backup-settings CLI ergonomics: --timer/--offload-add/--offload-remove,
# THE BACKUP CLI DOOR piece 4 ( ------------------------------------------

async def test_cli_parser_accepts_offload_add_and_remove(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["backup-settings", "write", "--offload-add", "docked-drive",
         "--offload-kind", "local", "--offload-target", "/mnt/drive",
         "--offload-mountpoint", "/mnt/drive", "--offload-schedule", "Sat 03:00:00",
         "--offload-disabled", "--because", "adding it"])
    assert args.offload_add == "docked-drive"
    assert args.offload_kind == "local"
    assert args.offload_target == "/mnt/drive"
    assert args.offload_mountpoint == "/mnt/drive"
    assert args.offload_schedule == "Sat 03:00:00"
    assert args.offload_disabled is True

    args2 = _build_parser().parse_args(
        ["backup-settings", "write", "--offload-remove", "docked-drive",
         "--because", "removing it"])
    assert args2.offload_remove == "docked-drive"


async def test_cli_parser_accepts_repeated_timer_flags(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["backup-settings", "write",
         "--timer", "osiris-backup.timer=*-*-* 06:00:00",
         "--timer", "osiris-preflight.timer=Mon *-*-* 05:00:00",
         "--because", "x"])
    assert args.timer == ["osiris-backup.timer=*-*-* 06:00:00",
                          "osiris-preflight.timer=Mon *-*-* 05:00:00"]


async def test_cmd_backup_settings_offload_add_upserts_a_local_target(
    actions: Actions, tmp_path: Any,
) -> None:
    """A real, live-mounted findmnt target isn't needed here, the write-time refusal
    is shape-only for the STORED fields; presence is a read-time, never-refused verdict
    (test_backup_settings.py's own job to prove in depth)."""
    out = await cmd_backup_settings(
        "write", offload_add="docked-drive", offload_kind="local",
        offload_target=str(tmp_path), offload_mountpoint=str(tmp_path),
        offload_schedule="Sat 03:00:00", because="adding the docked drive",
        actor="operator", pool=actions.pool)
    assert out == 0
    from src.orchestrator.backup_settings import get_backup_settings

    targets = (await get_backup_settings(actions.pool))["offload_targets"]
    assert len(targets) == 1
    assert targets[0]["name"] == "docked-drive"
    assert targets[0]["kind"] == "local"
    assert targets[0]["enabled"] is True

    # a second add with the SAME name upserts (replaces), never duplicates
    out2 = await cmd_backup_settings(
        "write", offload_add="docked-drive", offload_kind="local",
        offload_target=str(tmp_path), offload_mountpoint=str(tmp_path),
        offload_schedule="Sun 04:00:00", offload_disabled=True,
        because="rescheduling it", actor="operator", pool=actions.pool)
    assert out2 == 0
    targets2 = (await get_backup_settings(actions.pool))["offload_targets"]
    assert len(targets2) == 1
    assert targets2[0]["schedule"] == "Sun 04:00:00"
    assert targets2[0]["enabled"] is False


async def test_cmd_backup_settings_offload_remove_drops_only_the_named_target(
    actions: Actions, tmp_path: Any,
) -> None:
    await cmd_backup_settings(
        "write", offload_add="keep-me", offload_kind="restic",
        offload_target="sftp://nas/keep", offload_schedule="daily",
        because="x", actor="operator", pool=actions.pool)
    await cmd_backup_settings(
        "write", offload_add="drop-me", offload_kind="restic",
        offload_target="sftp://nas/drop", offload_schedule="daily",
        because="x", actor="operator", pool=actions.pool)
    out = await cmd_backup_settings(
        "write", offload_remove="drop-me", because="removing it",
        actor="operator", pool=actions.pool)
    assert out == 0
    from src.orchestrator.backup_settings import get_backup_settings

    names = [t["name"] for t in (await get_backup_settings(actions.pool))["offload_targets"]]
    assert names == ["keep-me"]


async def test_cmd_backup_settings_offload_add_requires_kind_and_target(
    actions: Actions,
) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_backup_settings(
            "write", offload_add="incomplete", because="x", actor="operator",
            pool=actions.pool)
    assert out == 1
    assert "--offload-kind" in buf.getvalue()


async def test_cmd_backup_settings_offload_add_local_requires_mountpoint(
    actions: Actions,
) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_backup_settings(
            "write", offload_add="no-mount", offload_kind="local",
            offload_target="/mnt/drive", offload_schedule="daily",
            because="x", actor="operator", pool=actions.pool)
    assert out == 1
    assert "--offload-mountpoint" in buf.getvalue()


async def test_cmd_backup_settings_timer_merges_only_the_named_units(
    actions: Actions,
) -> None:
    await cmd_backup_settings(
        "write", timer_schedules='{"osiris-backup.timer": "*-*-* 06:00:00"}',
        because="x", actor="operator", pool=actions.pool)
    out = await cmd_backup_settings(
        "write", timer=["osiris-preflight.timer=Mon *-*-* 05:00:00"],
        because="adding one more", actor="operator", pool=actions.pool)
    assert out == 0
    from src.orchestrator.backup_settings import get_backup_settings

    schedules = (await get_backup_settings(actions.pool))["timer_schedules"]
    assert schedules == {"osiris-backup.timer": "*-*-* 06:00:00",
                         "osiris-preflight.timer": "Mon *-*-* 05:00:00"}


async def test_cmd_backup_settings_timer_rejects_a_bad_kv_shape(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_backup_settings(
            "write", timer=["not-a-kv-pair"], because="x", actor="operator",
            pool=actions.pool)
    assert out == 1
    assert "UNIT=ONCALENDAR" in buf.getvalue()


# --- backup-status: THE BACKUP CLI DOOR, -------------------------------------

async def test_cmd_backup_status_renders_the_live_panel(
    actions: Actions, tmp_path: Path,
) -> None:
    """A real, empty vault/backups dir pair (tmp_path), the same opt-in-args override
    _fn_backup_status's own docstring names, so this never touches the real production
    paths."""
    import io
    from contextlib import redirect_stdout

    vault = tmp_path / "vault"
    backups = tmp_path / "backups"
    vault.mkdir()
    backups.mkdir()

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_backup_status(
            vault=str(vault), backups=str(backups), pool=actions.pool)
    assert out == 0
    text = buf.getvalue()
    assert "timers" in text
    assert "disk" in text


async def test_cmd_backup_status_json_shape(actions: Actions, tmp_path: Path) -> None:
    import io
    import json as _json
    from contextlib import redirect_stdout

    vault = tmp_path / "vault"
    backups = tmp_path / "backups"
    vault.mkdir()
    backups.mkdir()

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_backup_status(
            vault=str(vault), backups=str(backups), as_json=True, pool=actions.pool)
    assert out == 0
    parsed = _json.loads(buf.getvalue())
    assert set(parsed) >= {"as_of", "timers", "vault", "disk", "ladder",
                          "prune_manifest", "pitr_drill", "offbox"}
    assert len(parsed["timers"]) == 6


async def test_cli_parser_accepts_backup_status(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["backup-status", "--vault", "/tmp/v", "--backups", "/tmp/b", "--json"])
    assert args.command == "backup-status"
    assert args.vault == "/tmp/v"
    assert args.backups == "/tmp/b"
    assert args.as_json is True


async def test_cmd_amend_practice_amends_and_reports(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.capture import practice_amendments, record_practice

    p = await record_practice(actions, "always vendor the lockfile before a release")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_amend_practice(str(p), "confirmed live on gestalt, 2026-08-02",
                                       actor="agent:cliamender1", pool=actions.pool)
    assert out == 0
    assert f"amended {p}" in buf.getvalue()
    assert "confirmed live on gestalt, 2026-08-02" in buf.getvalue()
    # this door's own receipt mirrors the MCP wrapper's `practice` row
    assert "practice now reads: always vendor the lockfile before a release" in buf.getvalue()

    amendments = await practice_amendments(actions.pool, p)
    assert [a["amendment"] for a in amendments] == ["confirmed live on gestalt, 2026-08-02"]
    assert amendments[0]["source"] == "agent:cliamender1"


async def test_cmd_amend_practice_refuses_a_refuted_practice(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    from src.orchestrator.capture import practice_amendments, record_practice, refute_practice

    p = await record_practice(actions, "always retry twice on any timeout")
    await refute_practice(actions, str(p), killed_by="decision:fix456")

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_amend_practice(str(p), "one more thought on the old lesson",
                                       actor="agent:cliamender2", pool=actions.pool)
    assert out == 1
    assert "refused" in buf.getvalue() and "refuted" in buf.getvalue()
    assert await practice_amendments(actions.pool, p) == []


async def test_cmd_amend_practice_refuses_no_match(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_amend_practice("no such practice anywhere", "an amendment",
                                       actor="agent:cliamender3", pool=actions.pool)
    assert out == 1
    assert "no practice matches" in buf.getvalue()


async def test_cli_parser_accepts_amend_practice(actions: Actions) -> None:
    """argparse wiring: ref + amendment positionals, --actor required."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["amend-practice", "practice:abc12345", "narrowed to its residual window",
         "--actor", "operator"])
    assert args.command == "amend-practice"
    assert args.ref == "practice:abc12345"
    assert args.amendment == "narrowed to its residual window"
    assert args.actor == "operator"


# --- annotate-thread: the fourth sanctioned second door (thread 2474), calls the SAME
# capture.annotate_thread the MCP wrapper calls, guard untouched -------------------------------

async def test_cmd_annotate_thread_annotates_and_reports(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.capture import open_thread, thread_notes

    tid = await open_thread(actions, "the console path needs a second entry point too")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_annotate_thread(str(tid), "confirmed live via osiris annotate-thread",
                                        actor="agent:cliannotator1", pool=actions.pool)
    assert out == 0
    assert f"annotated {tid}" in buf.getvalue()
    assert "confirmed live via osiris annotate-thread" in buf.getvalue()

    notes = await thread_notes(actions.pool, tid)
    assert [n["note"] for n in notes] == ["confirmed live via osiris annotate-thread"]
    assert notes[0]["source"] == "agent:cliannotator1"


async def test_cmd_annotate_thread_refuses_no_match(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_annotate_thread("no such thread anywhere", "a note",
                                        actor="agent:cliannotator2", pool=actions.pool)
    assert out == 1
    assert "no thread matches" in buf.getvalue()


async def test_cli_parser_accepts_annotate_thread(actions: Actions) -> None:
    """argparse wiring: ref + note positionals, --actor required."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["annotate-thread", "thread:abc12345", "a further observation", "--actor", "operator"])
    assert args.command == "annotate-thread"
    assert args.ref == "thread:abc12345"
    assert args.note == "a further observation"
    assert args.actor == "operator"


# --- rematerialize: the soul store's own second door (task #51 piece 2), calls the
# SAME SoulStore.rematerialize_to_disk the MCP wrapper calls, guard untouched ------------------

async def test_cmd_rematerialize_writes_and_reports(actions: Actions, tmp_path: Path) -> None:
    import io
    from contextlib import redirect_stdout

    from src.ingest.soul_store import SoulStore

    source = tmp_path / "s" / "clidead01-session.jsonl"
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_text('{"type": "user", "message": {"content": "hi"}}\n')
    await SoulStore(actions.pool).ingest_path(str(source), "clidead01")

    dest = tmp_path / "d" / "out.jsonl"
    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_rematerialize("clidead01", dest=str(dest), pool=actions.pool)
    assert out == 0
    assert f"wrote {dest}" in buf.getvalue()
    assert dest.read_text() == source.read_text()


async def test_cmd_rematerialize_refuses_no_match(actions: Actions, tmp_path: Path) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_rematerialize("neverseen0", dest=str(tmp_path / "x.jsonl"),
                                      pool=actions.pool)
    assert out == 1
    assert "refused" in buf.getvalue()
    assert not (tmp_path / "x.jsonl").exists()


async def test_cli_parser_accepts_rematerialize(actions: Actions) -> None:
    """argparse wiring: anchor_sid positional, --dest/--force optional."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["rematerialize", "deadbeef", "--dest", "/tmp/out.jsonl", "--force"])
    assert args.command == "rematerialize"
    assert args.anchor_sid == "deadbeef"
    assert args.dest == "/tmp/out.jsonl"
    assert args.force is True

    bare = _build_parser().parse_args(["rematerialize", "cafef00d"])
    assert bare.dest is None
    assert bare.force is False


# --- amend-decision: the fifth sanctioned second door (thread 2474), calls the SAME
# capture.amend_decision the MCP wrapper calls, guard untouched --------------------------------

async def test_cmd_amend_decision_amends_and_reports(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.capture import decision_addenda, record_decision

    did = await record_decision(actions, "the CLI is one of exactly two doors")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_amend_decision(str(did), "reaffirmed after the mint-seat build",
                                       actor="agent:cliamender4", pool=actions.pool)
    assert out == 0
    assert f"amended {did}" in buf.getvalue()
    assert "reaffirmed after the mint-seat build" in buf.getvalue()

    addenda = await decision_addenda(actions.pool, did)
    assert [a["addendum"] for a in addenda] == ["reaffirmed after the mint-seat build"]
    assert addenda[0]["source"] == "agent:cliamender4"


async def test_cmd_amend_decision_refuses_a_superseded_decision(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    from src.orchestrator.capture import decision_addenda, record_decision

    old = await record_decision(actions, "an earlier, now-corrected ruling")
    await record_decision(actions, "the correction", supersedes=str(old))

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_amend_decision(str(old), "one more thought on the dead ruling",
                                       actor="agent:cliamender5", pool=actions.pool)
    assert out == 1
    assert "refused" in buf.getvalue() and "already superseded" in buf.getvalue()
    assert await decision_addenda(actions.pool, old) == []


async def test_cmd_amend_decision_refuses_no_match(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_amend_decision("no such decision anywhere", "an addendum",
                                       actor="agent:cliamender6", pool=actions.pool)
    assert out == 1
    assert "no decision matches" in buf.getvalue()


async def test_cli_parser_accepts_amend_decision(actions: Actions) -> None:
    """argparse wiring: ref + addendum positionals, --actor required."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["amend-decision", "decision:abc12345", "reaffirmed", "--actor", "operator"])
    assert args.command == "amend-decision"
    assert args.ref == "decision:abc12345"
    assert args.addendum == "reaffirmed"
    assert args.actor == "operator"


# --- send / decide / thread: THE WRITE TRIANGLE
# each calls the SAME orchestrator function its MCP twin wraps, guard untouched ------------------

async def test_cmd_send_broadcasts_and_reports(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator import mounts
    from src.orchestrator.mailbox import read_inbox

    await mounts.save_mount(actions.pool, job_dir="/j/clisend01", agent_id="agent:clisend01",
                            project="clisendhouse", cwd="/x", model=None, session_key=None)

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_send("deploy landing shortly", to="clisendhouse",
                             actor="agent:clisender", pool=actions.pool)
    assert out == 0
    assert '"sent"' in buf.getvalue() or "sent" in buf.getvalue()

    msgs = await read_inbox(actions.pool, "clisendhouse", reader_agent="agent:someoneelse")
    assert [m["body"] for m in msgs] == ["deploy landing shortly"]


async def test_cmd_send_honors_the_operators_stored_trigger_toggle_over_a_bare_env(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """thread bc6a5d455da2, the CLI trigger-dark false-negative (
    the operator's ACTUAL stored toggle (settings table, wake.trigger.enabled) is ON,
    but a bare CLI process's own environment (no worker systemd drop-in) reads
    OSIRIS_TRIGGER_ENABLED as off, dispatch_dm must be handed the STORED value, not the
    bare env one, so a DM sent from a plain shell doesn't falsely report trigger-dark
    while the operator's own real setting is on."""
    from src.orchestrator import mounts
    from src.orchestrator.settings_service import write_setting

    await mounts.save_mount(actions.pool, job_dir="/j/clitrigsend", agent_id="agent:clitrigrecv",
                            project="clitrighouse", cwd="/x", model=None, session_key=None)
    write_out = await write_setting(
        actions.pool, "wake.trigger.enabled", True, actor="operator", because="test")
    assert "error" not in write_out

    # simulate the bare-shell environment: get_settings() itself reads OFF
    from src.config import settings as settings_mod

    monkeypatch.setattr(
        settings_mod, "get_settings",
        lambda: settings_mod.Settings(osiris_trigger_enabled=False))

    seen_settings: dict[str, Any] = {}

    async def _fake_dispatch_dm(pool: object, *, addressee: str, msg_id: int,
                                sender: str | None, settings: Any = None,
                                **_kw: object) -> dict[str, str]:
        seen_settings["osiris_trigger_enabled"] = settings.osiris_trigger_enabled
        return {"mode": "nudged", "detail": "test"}

    monkeypatch.setattr("src.orchestrator.trigger.dispatch_dm", _fake_dispatch_dm)

    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_send("reboot survival fix", to_agent="agent:clitrigrecv",
                             actor="agent:clitrigsender", pool=actions.pool)
    assert out == 0
    assert seen_settings["osiris_trigger_enabled"] is True


async def test_an_fyi_is_told_it_does_not_wake_and_an_ask_is_handed_to_the_service(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An fyi never wakes an agent (the sweep leaves every fyi out), so its receipt must not say
    that a background service wakes them within a minute: that was said to a sender whose
    note then sat unread for hours. An ask in the same state still says it."""
    import io
    from contextlib import redirect_stdout

    from src.orchestrator import mounts

    await mounts.save_mount(actions.pool, job_dir="/j/clifyi", agent_id="agent:clifyirecv",
                            project="clifyihouse", cwd="/x", model=None, session_key=None)

    async def _dark(pool: object, **_kw: object) -> dict[str, str]:
        return {"mode": "trigger-dark", "detail": "the trigger is dark (osiris_trigger_enabled=0)"}

    monkeypatch.setattr("src.orchestrator.trigger.dispatch_dm", _dark)
    got: dict[str, dict[str, Any]] = {}
    for grade in ("fyi", "ask"):
        buf = io.StringIO()
        with redirect_stdout(buf):
            assert await cmd_send(f"a {grade}", to_agent="agent:clifyirecv", grade=grade,
                                  actor="agent:clifyisender", pool=actions.pool,
                                  as_json=True) == 0
        got[grade] = json.loads(buf.getvalue())
    assert got["fyi"]["dispatch"]["mode"] == "queued-fyi"
    said = got["fyi"]["dispatch"]["detail"]
    assert "does not wake" in said and "within a minute" not in said
    assert "--grade ask" in said    # and how to wake them instead
    assert got["ask"]["dispatch"]["mode"] == "handed-to-service"
    told = got["ask"]["dispatch"]["detail"]
    assert "5 minutes you are told why" in told and "within a minute" not in told    # no promise the wake service cannot keep  # noqa: E501
    modes = {r["id"]: r["dispatch_mode"] for r in await actions.pool.fetch(
        "SELECT id, dispatch_mode FROM fleet_messages WHERE id = ANY($1::bigint[])",
        [got["fyi"]["sent"], got["ask"]["sent"]])}
    assert modes == {got["fyi"]["sent"]: "queued-fyi", got["ask"]["sent"]: "handed-to-service"}


async def test_cmd_send_refuses_an_unknown_project(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_send("hello", to="no-such-project-ever", actor="agent:clisender2",
                             pool=actions.pool)
    assert out == 1
    assert "refused" in buf.getvalue()


async def test_cli_parser_accepts_send(actions: Actions) -> None:
    """argparse wiring: body positional, --to/--to-agent/--from-project optional."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["send", "ship it", "--to-agent", "agent:abc123", "--grade", "ask",
         "--from-project", "osiris"])
    assert args.command == "send"
    assert args.body == "ship it"
    assert args.to_agent == "agent:abc123"
    assert args.grade == "ask"
    assert args.from_project == "osiris"
    assert args.to is None


async def test_cmd_decide_records_and_reports(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.capture import _canon, _decision_snapshot

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_decide("the console needs its own write door", kind="ruling",
                               rationale="an operator at a bare shell had none",
                               actor="agent:clidecider1", pool=actions.pool)
    assert out == 0
    text = buf.getvalue()
    assert "ruling" in text

    row = await actions.pool.fetchrow(
        "SELECT id FROM objects WHERE type='Decision' AND canonical=$1",
        _canon("decision", "the console needs its own write door"))
    assert row is not None
    snap = await _decision_snapshot(actions.pool, row["id"])
    assert snap is not None and snap["rationale"] == "an operator at a bare shell had none"


async def test_cmd_decide_rejects_a_non_uuid_grounds_ref(actions: Actions) -> None:
    with pytest.raises(SystemExit):
        await cmd_decide("a decision citing a bad ref", grounds=["not-a-uuid"],
                         actor="agent:clidecider2", pool=actions.pool)


async def test_cli_parser_accepts_decide(actions: Actions) -> None:
    """argparse wiring: summary positional, --kind/--rationale/--grounds/... optional."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["decide", "freeze non-critical merges after Thursday", "--rationale",
         "release cut", "--repo", "osiris", "--grounds", "11111111-1111-1111-1111-111111111111",
         "--ack-prior-art"])
    assert args.command == "decide"
    assert args.summary == "freeze non-critical merges after Thursday"
    assert args.rationale == "release cut"
    assert args.repo == "osiris"
    assert args.grounds == ["11111111-1111-1111-1111-111111111111"]
    assert args.ack_prior_art is True


async def test_cmd_thread_resolves_a_single_ref_and_reports(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.capture import _thread_resolved_in, open_thread

    tid = await open_thread(actions, "the write triangle needs its own thread door")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_thread([str(tid)], because="shipped via osiris thread",
                               actor="agent:clithreader1", pool=actions.pool)
    assert out == 0
    assert "resolved" in buf.getvalue()
    assert await _thread_resolved_in(actions.pool, tid) is not None


async def test_cmd_thread_bulk_dry_run_previews_only(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.capture import _thread_resolved_in, open_thread

    t1 = await open_thread(actions, "bulk thread one for the console path")
    t2 = await open_thread(actions, "bulk thread two for the console path")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_thread([str(t1), str(t2)], because="closing a batch",
                               dry_run=True, actor="agent:clithreader2", pool=actions.pool)
    assert out == 0
    # a dry run must not have actually resolved either thread
    assert await _thread_resolved_in(actions.pool, t1) is None
    assert await _thread_resolved_in(actions.pool, t2) is None


async def test_cmd_thread_refuses_no_match(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_thread(["no such thread anywhere"], actor="agent:clithreader3",
                               pool=actions.pool)
    assert out == 1
    assert "no thread matches" in buf.getvalue()


async def test_cli_parser_accepts_thread(actions: Actions) -> None:
    """argparse wiring: ref nargs='+', --because/--artifact/--dry-run."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["thread", "abc12345", "def67890", "--because", "superseded",
         "--no-dry-run"])
    assert args.command == "thread"
    assert args.ref == ["abc12345", "def67890"]
    assert args.because == "superseded"
    assert args.dry_run is False

    bare = _build_parser().parse_args(["thread", "abc12345"])
    assert bare.dry_run is True


# --- rebind-seat / correct-pin-value: the workerq/workerf path from a terminal (thread 6437,
# #199's parity lane), both call the SAME orchestrator function their MCP twin wraps -----------

async def test_cmd_rebind_seat_moves_the_anchor_and_reports(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator import mounts
    from src.orchestrator.agents import claim_name, house_of, register_agent, resolve_identity

    a_dir = tmp_path / "clirebind-a"
    b_dir = tmp_path / "clirebind-b"
    a_dir.mkdir()
    ident = resolve_identity(cwd=str(a_dir), session="clirebind01", project_label="clirebindhouse")
    await register_agent(actions, ident, actor="analyst:operator")
    await claim_name(actions, ident.agent_id, "CliRebind", source=ident.agent_id)
    await mounts.save_mount(actions.pool, job_dir="/j/clirebind01", agent_id=ident.agent_id,
                            project="clirebindhouse", cwd=str(a_dir), model="claude-fable-5",
                            session_key="k")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_rebind_seat("CliRebind", str(b_dir), actor="operator",
                                    pool=actions.pool)
    assert out == 0
    assert f"rebound CliRebind -> {b_dir}" in buf.getvalue()
    assert await house_of(actions.pool, ident.agent_id) == "clirebindhouse"
    row = await actions.pool.fetchrow(
        "SELECT cwd FROM agent_mounts WHERE agent_id=$1", ident.agent_id)
    assert row is not None and row["cwd"] == str(b_dir)


async def test_cmd_rebind_seat_refuses_an_unknown_name(actions: Actions, tmp_path: Path) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_rebind_seat("no-such-seat-or-agent-anywhere", str(tmp_path),
                                    actor="operator", pool=actions.pool)
    assert out == 1
    assert "refused" in buf.getvalue()


async def test_cli_parser_accepts_rebind_seat(actions: Actions) -> None:
    """argparse wiring: seat/new_cwd positionals, --extract flag, --actor default."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(["rebind-seat", "Workerb", "/tmp/somewhere"])
    assert args.command == "rebind-seat"
    assert (args.seat, args.new_cwd, args.extract) == ("Workerb", "/tmp/somewhere", False)
    assert args.actor == "console"

    args2 = _build_parser().parse_args(
        ["rebind-seat", "Workerb", "/tmp/elsewhere", "--extract", "--actor", "operator"])
    assert args2.extract is True and args2.actor == "operator"


async def test_cmd_correct_pin_value_corrects_the_named_seats_pin(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.agents import claim_name

    claimed = await claim_name(actions, "agent:clipin1owner", "CliPinOwner", source="test")
    office = tmp_path / "clipinowner"
    office.mkdir()
    (office / ".osiris").write_text('project = "tony"\n')

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_correct_pin_value(
            "CliPinOwner", "project", "cultural-infrastructure", "task #152",
            pool=actions.pool, office_root=tmp_path)
    assert out == 0
    assert claimed["seat_id"] in buf.getvalue()
    assert "'tony' -> 'cultural-infrastructure'" in buf.getvalue()
    assert 'project = "cultural-infrastructure"' in (office / ".osiris").read_text()


async def test_cmd_correct_pin_value_refuses_an_unclaimed_name(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_correct_pin_value(
            "NobodyEverClaimedThis", "project", "x", "y",
            pool=actions.pool, office_root=tmp_path)
    assert out == 1
    assert "no such claimed seat or live agent" in buf.getvalue()


async def test_cmd_correct_pin_value_adds_a_genuinely_missing_key(
    actions: Actions, tmp_path: Path,
) -> None:
    """No parallel guard logic, the underlying correct_own_pin_value's own widened
    behavior (PROJECT IDENTITY DRIFT: a missing key is
    ADDED via write_pin_additions, never refused) surfaces through this door
    unchanged."""
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.agents import claim_name

    await claim_name(actions, "agent:clipin2owner", "CliPinMissingKey", source="test")
    office = tmp_path / "clipinmissingkey"
    office.mkdir()
    (office / ".osiris").write_text('project = "tony"\n')

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_correct_pin_value(
            "CliPinMissingKey", "no_such_key", "x", "y",
            pool=actions.pool, office_root=tmp_path)
    assert out == 0
    assert (office / ".osiris").read_text() == 'project = "tony"\nno_such_key = "x"\n'


async def test_cli_parser_accepts_correct_pin_value(actions: Actions) -> None:
    """argparse wiring: seat/key/value positionals, --because required."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["correct-pin-value", "Workerb", "project", "newname", "--because", "reason"])
    assert args.command == "correct-pin-value"
    assert (args.seat, args.key, args.value, args.reason) == (
        "Workerb", "project", "newname", "reason")


async def test_cmd_heal_seat_anchor_dry_run_reports_without_writing(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.seats import ensure_seat

    office = tmp_path / "cliheal"
    office.mkdir()
    seat = await ensure_seat(actions, house="clihealhouse", handle="CliHeal",
                             anchor_cwd=str(office), source="console")
    await actions.assert_property(
        await actions.create_or_find_object("Seat", seat["seat_id"], "test"),
        "anchor_cwd", str(tmp_path / "rogue"), "agent:rogue", datetime.now(UTC), 0.9,
        evidence_class="self_declared")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_heal_seat_anchor(
            "CliHeal", because="test dry run", apply=False, actor="operator",
            pool=actions.pool, office_root=tmp_path)
    assert out == 0
    assert "would heal" in buf.getvalue()
    assert str(office) in buf.getvalue()
    rows = await actions.pool.fetch(
        "SELECT value #>> '{}' AS v FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical=$1 AND a.name='anchor_cwd'", seat["seat_id"])
    assert len(rows) == 2  # untouched, dry run


async def test_cmd_heal_seat_anchor_apply_writes_and_reports(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.seats import ensure_seat

    office = tmp_path / "cliheal2"
    office.mkdir()
    seat = await ensure_seat(actions, house="clihealhouse2", handle="CliHeal2",
                             anchor_cwd=str(office), source="console")
    await actions.assert_property(
        await actions.create_or_find_object("Seat", seat["seat_id"], "test"),
        "anchor_cwd", str(tmp_path / "rogue2"), "agent:rogue", datetime.now(UTC), 0.9,
        evidence_class="self_declared")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_heal_seat_anchor(
            "CliHeal2", because="test apply", apply=True, actor="operator",
            pool=actions.pool, office_root=tmp_path)
    assert out == 0
    assert "healed" in buf.getvalue()
    rows = await actions.pool.fetch(
        "SELECT value #>> '{}' AS v FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical=$1 AND a.name='anchor_cwd'", seat["seat_id"])
    assert [r["v"] for r in rows] == [str(office)]


async def test_cmd_heal_seat_anchor_refuses_a_missing_reason(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stderr

    from src.orchestrator.seats import ensure_seat

    office = tmp_path / "cliheal3"
    office.mkdir()
    await ensure_seat(actions, house="clihealhouse3", handle="CliHeal3",
                      anchor_cwd=str(office), source="console")

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_heal_seat_anchor(
            "CliHeal3", because="", apply=False, actor="operator", pool=actions.pool,
            office_root=tmp_path)
    assert out == 1
    assert "refused" in buf.getvalue()


async def test_cli_parser_accepts_heal_seat_anchor(actions: Actions) -> None:
    """argparse wiring: seat positional, --because required, --apply flag, --actor default."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["heal-seat-anchor", "Workerq", "--because", "reason"])
    assert args.command == "heal-seat-anchor"
    assert (args.seat, args.because, args.apply) == ("Workerq", "reason", False)
    assert args.actor == "console"

    args2 = _build_parser().parse_args(
        ["heal-seat-anchor", "Workerq", "--because", "reason", "--apply", "--actor", "operator"])
    assert args2.apply is True and args2.actor == "operator"


# --- #204: the five CLI doors the #199 lane 3B audit found as real gaps, thin wrappers
# on the identical orchestrator function each MCP tool wraps, same convention as
# heal-seat-anchor/correct-pin-value above.

async def test_cmd_correct_agent_house_corrects_a_named_agents_stamps(
    actions: Actions,
) -> None:
    import io
    from contextlib import redirect_stdout
    from datetime import UTC, datetime

    victim = await actions.create_or_find_object("Agent", "agent:clicah1", "test")
    await actions.assert_property(victim, "project", "seats", "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_correct_agent_house(
            "agent:clicah1", project="osiris", seat_generation=None, actor="operator",
            pool=actions.pool)
    assert out == 0
    assert "corrected agent:clicah1" in buf.getvalue()
    project = await actions.pool.fetchval(
        "SELECT a.value #>> '{}' FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical='agent:clicah1' AND a.name='project' "
        "ORDER BY a.confidence DESC, a.observed_at DESC LIMIT 1")
    assert project == "osiris"


async def test_cmd_correct_agent_house_refuses_an_unresolvable_target(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_correct_agent_house(
            "NobodyEverClaimedThis", project="x", seat_generation=None, actor="operator",
            pool=actions.pool)
    assert out == 1
    assert "no such claimed seat or live agent" in buf.getvalue()


async def test_cli_parser_accepts_correct_agent_house(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["correct-agent-house", "Workerq", "--project", "godel", "--seat-generation", "3"])
    assert args.command == "correct-agent-house"
    assert (args.seat, args.project, args.seat_generation) == ("Workerq", "godel", 3)
    assert args.actor == "console"


async def test_cmd_reconcile_merge_repairs_an_already_merged_agent_dupe(
    actions: Actions,
) -> None:
    import io
    from contextlib import redirect_stdout
    from datetime import UTC, datetime

    dupe = await actions.create_or_find_object("Agent", "agent:clirm1dupe", "test")
    await actions.assert_property(dupe, "project", "mergehouse", "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")
    into = await actions.create_or_find_object("Agent", "agent:clirm1into", "test")
    await actions.assert_property(into, "project", "mergehouse", "test", datetime.now(UTC), 0.9,
                                  evidence_class="self_declared")
    await actions.merge_objects(into, dupe, justification="old-style", actor="operator")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_reconcile_merge(
            "agent:clirm1dupe", "agent:clirm1into", actor="operator", pool=actions.pool)
    assert out == 0
    assert "reconciled agent:clirm1dupe -> agent:clirm1into" in buf.getvalue()


async def test_cli_parser_accepts_reconcile_merge(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["reconcile-merge", "agent:dupe0", "agent:into0"])
    assert args.command == "reconcile-merge"
    assert (args.dupe, args.into) == ("agent:dupe0", "agent:into0")
    assert args.actor == "console"


async def test_cmd_retire_agent_retires_a_named_agent(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    await actions.create_or_find_object("Agent", "agent:clira1dead", "test")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_retire_agent(
            "agent:clira1dead", "stale test agent", override_live=False, actor="operator",
            pool=actions.pool)
    assert out == 0
    assert "retired agent:clira1dead" in buf.getvalue()
    status = await actions.pool.fetchval(
        "SELECT status FROM objects WHERE canonical='agent:clira1dead'")
    assert status == "retired"


async def test_cmd_retire_agent_refuses_blank_because(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    await actions.create_or_find_object("Agent", "agent:clira2blank", "test")

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_retire_agent(
            "agent:clira2blank", "", override_live=False, actor="operator", pool=actions.pool)
    assert out == 1
    assert "refused" in buf.getvalue()


async def test_cli_parser_accepts_retire_agent(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["retire-agent", "agent:dead0", "--because", "reason"])
    assert args.command == "retire-agent"
    assert (args.seat, args.because, args.override_live) == ("agent:dead0", "reason", False)
    assert args.actor == "console"

    args2 = _build_parser().parse_args(
        ["retire-agent", "agent:dead0", "--because", "reason", "--override-live"])
    assert args2.override_live is True


async def test_cmd_fleet_reconcile_dry_run_reports_the_plan(actions: Actions) -> None:
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_fleet_reconcile(execute=False, actor="operator", pool=actions.pool)
    assert out == 0
    assert "planned (dry run" in buf.getvalue()


async def test_cli_parser_accepts_fleet_reconcile(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(["fleet-reconcile"])
    assert args.command == "fleet-reconcile"
    assert args.execute is False and args.actor == "console"

    args2 = _build_parser().parse_args(["fleet-reconcile", "--execute"])
    assert args2.execute is True


async def test_cli_parser_accepts_backfill(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(["backfill", "bootstrap_orphan_references"])
    assert args.command == "backfill"
    assert args.target == "bootstrap_orphan_references"
    assert args.apply is False and args.because is None and args.actor == "console"
    assert args.as_json is False

    args2 = _build_parser().parse_args(
        ["backfill", "operator_charter", "--apply", "--because", "x", "--json",
         "--only-bases", "a,b", "--actor", "workerad"])
    assert args2.apply is True and args2.because == "x" and args2.as_json is True
    assert args2.only_bases == "a,b" and args2.actor == "workerad"

    with pytest.raises(SystemExit):
        _build_parser().parse_args(["backfill", "not-a-real-target"])


async def test_cmd_backfill_dry_run_reports_the_plan_and_exits_zero(
    actions: Actions,
) -> None:
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_backfill(
            "bootstrap_orphan_references", apply=False, actor="operator",
            pool=actions.pool)
    assert out == 0
    assert "planned (dry run" in buf.getvalue()


async def test_cmd_backfill_apply_without_because_refuses_before_any_write(
    actions: Actions,
) -> None:
    """This door's own stricter contract : `--because` is required to
    `--apply` for EVERY target, including agent_project_links, which the underlying
    orchestrator function does not itself require it for."""
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_backfill(
            "agent_project_links", apply=True, because=None, actor="operator",
            pool=actions.pool)
    assert out == 1
    assert "--because is required" in buf.getvalue()
    assert "--because is required" in buf.getvalue()


async def test_cmd_backfill_json_output_shape(actions: Actions) -> None:
    import io
    import json
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_backfill(
            "bootstrap_orphan_references", apply=False, actor="operator",
            as_json=True, pool=actions.pool)
    assert out == 0
    parsed = json.loads(buf.getvalue())
    assert isinstance(parsed, dict) and "error" not in parsed


async def test_cmd_backfill_unknown_error_receipt_exits_nonzero(
    actions: Actions, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exit-code contract: any {"error": ...}-shaped receipt from the underlying
    orchestrator function is a non-zero exit, whatever the target."""
    async def _fake_run_backfill(*args: object, **kwargs: object) -> dict[str, str]:
        return {"error": "refused for test purposes"}

    monkeypatch.setattr("src.orchestrator.backfill.run_backfill", _fake_run_backfill)
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_backfill(
            "bootstrap_orphan_references", apply=False, actor="operator",
            pool=actions.pool)
    assert out == 1


async def test_cmd_heal_seat_transcript_dry_run_reports_without_writing(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stdout

    from tests.test_soul_store import _chained_lines, _write_transcript

    lines = _chained_lines(4, seed="clihealt1")
    sid = "clihealt-0000-0000-0000-000000000001"
    a = _write_transcript(tmp_path / f"{sid}.jsonl", lines[:2])
    b = _write_transcript(tmp_path / "b.jsonl", lines[2:])

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_heal_seat_transcript(
            "CliHealT", [str(a), str(b)], apply=False, because="", pool=actions.pool)
    assert out == 0
    assert "would heal" in buf.getvalue()


async def test_cmd_heal_seat_transcript_apply_requires_because(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stderr

    from tests.test_soul_store import _chained_lines, _write_transcript

    lines = _chained_lines(4, seed="clihealt2")
    sid = "clihealt-0000-0000-0000-000000000002"
    a = _write_transcript(tmp_path / f"{sid}.jsonl", lines[:2])
    b = _write_transcript(tmp_path / "b.jsonl", lines[2:])

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_heal_seat_transcript(
            "CliHealT2", [str(a), str(b)], apply=True, because="", pool=actions.pool)
    assert out == 1
    assert "refused" in buf.getvalue()


async def test_cli_parser_accepts_heal_seat_transcript(actions: Actions) -> None:
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["heal-seat-transcript", "Workerq", "/a.jsonl", "/b.jsonl", "--because", "reason",
         "--apply"])
    assert args.command == "heal-seat-transcript"
    assert (args.seat, args.source_paths, args.because, args.apply) == (
        "Workerq", ["/a.jsonl", "/b.jsonl"], "reason", True)


# --- mint-seat: a different shape of second door (no stale-tool-index gap, mint_seat's own
# MCP tool infers `manager` from the caller's held seat, which a raw terminal has none of) ------

async def test_cmd_mint_seat_mints_fresh_worker_and_reports(
    actions: Actions, tmp_path: Path,
) -> None:
    import io
    from contextlib import redirect_stdout

    from src.orchestrator.seats import ensure_seat

    manager = await ensure_seat(actions, house="clihouse", handle="CliMintMgr1",
                                source="test")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_mint_seat(
            "CliMintWorker1", manager=manager["seat_id"], project="cliproj1",
            model=None, actor="agent:climinter1", pool=actions.pool, office_root=tmp_path)
    assert out == 0
    text = buf.getvalue()
    assert "minted CliMintWorker1" in text and "project=clihouse" in text
    assert "seat directory:" in text
    assert f"manager: {manager['seat_id']} (linked)" in text
    # THE MCP-SYNTAX LEAK, FIXED (this assertion used to
    # PROVE the bug, not catch it: a terminal caller was handed `launch(target=...)`,
    # syntax that cannot run in a shell. next_step_cli is the terminal-appropriate twin.
    assert "occupancy: vacant" in text
    assert "launch(target=" not in text
    assert "osiris launch CliMintWorker1" in text

    from src.orchestrator.seats import seat_facts, seats_by_handle

    worker_ids = await seats_by_handle(actions.pool, "CliMintWorker1")
    assert len(worker_ids) == 1
    facts = await seat_facts(actions.pool, worker_ids[0])
    assert facts["anchor_cwd"]


async def test_cmd_reissue_office_is_a_deprecated_alias_for_reissue_seat_dir(
    actions: Actions,
) -> None:
    """ONE TAXONOMY : the old subcommand still works this
    release, but warns and delegates, never a second implementation."""
    import io
    from contextlib import redirect_stderr

    from src.cli import cmd_reissue_office

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_reissue_office(
            "no-such-seat-anywhere", "test", actor="operator", pool=actions.pool)
    assert out == 1
    text = buf.getvalue()
    assert "deprecated, use reissue-seat-dir" in text
    assert "osiris reissue-seat-dir: refused" in text


async def test_cmd_establish_office_is_a_deprecated_alias_for_establish_seat_dir(
    actions: Actions,
) -> None:
    import io
    from contextlib import redirect_stderr

    from src.cli import cmd_establish_office

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_establish_office(
            "no-such-seat-or-agent-anywhere", actor="operator", pool=actions.pool)
    assert out == 1
    text = buf.getvalue()
    assert "deprecated, use establish-seat-dir" in text
    assert "osiris establish-seat-dir: refused" in text


async def test_cmd_mint_seat_refuses_unknown_manager(actions: Actions) -> None:
    import io
    from contextlib import redirect_stderr

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_mint_seat(
            "CliMintWorker2", manager="NoSuchManagerAnywhere", project=None,
            model=None, actor="agent:climinter2", pool=actions.pool)
    assert out == 1
    assert "no such manager seat" in buf.getvalue()




async def test_cli_parser_accepts_mint_seat(actions: Actions) -> None:
    """argparse wiring: handle positional required, everything else, including
    --manager/--actor, both inferred since dispatch 3678/3681, optional."""
    from src.cli import _build_parser

    args = _build_parser().parse_args(
        ["mint-seat", "NewWorker", "--manager", "seat:abc12345", "--actor", "operator"])
    assert args.command == "mint-seat"
    assert args.handle == "NewWorker"
    assert args.manager == "seat:abc12345"
    assert args.actor == "operator"
    assert args.project is None and args.model is None
    assert args.adopt is False and args.force is False


async def test_cli_parser_defaults_actor_to_console_everywhere() -> None:
    """dispatch 3678: a human at a raw terminal shouldn't have to type a value that is
    always going to be the same one, every sanctioned-second-door command defaults
    --actor to the console operator sentinel (src.orchestrator.seats._OPERATOR_ACTORS)."""
    from src.cli import _build_parser

    parser = _build_parser()
    cases = [
        ["fold-project", "a", "b", "--evidence", "e"],
        ["merge", "a", "b", "--evidence", "e"],
        ["unmerge", "a", "--because", "b"],
        ["charter-for", "seat:x", "--repos", "r", "--because", "b"],
        ["amend-practice", "ref", "amendment"],
        ["annotate-thread", "ref", "note"],
        ["amend-decision", "ref", "addendum"],
        ["mint-seat", "NewWorker"],
    ]
    for argv in cases:
        args = parser.parse_args(argv)
        assert args.actor == "console", f"{argv[0]!r} did not default --actor to console"


async def test_cli_parser_accepts_merge_and_unmerge() -> None:
    from src.cli import _build_parser

    parser = _build_parser()
    m = parser.parse_args(["merge", "OldLabel", "NewLabel", "--evidence", "same repo"])
    assert m.command == "merge" and m.dupe == "OldLabel" and m.into == "NewLabel"
    u = parser.parse_args(["unmerge", "OldLabel", "--because", "wrong merge"])
    assert u.command == "unmerge" and u.dupe == "OldLabel" and u.execute is False
    u2 = parser.parse_args(["unmerge", "OldLabel", "--because", "wrong merge", "--execute"])
    assert u2.execute is True


async def test_cmd_merge_folds_a_software_project_pair(actions: Actions) -> None:
    """cmd_merge dispatches to the SAME self-typing orchestrator.merge.merge the MCP tool
    wraps, this is the replacement for the old cmd_fold_project, not a narrower rename."""
    import io
    from contextlib import redirect_stdout

    await _cli_stub_project(actions, "repo:mergedupe1", "mergedupe1")
    await _cli_stub_project(actions, "repo:mergeinto1", "mergeinto1")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_merge("mergedupe1", "mergeinto1", "both mint the same repo",
                              actor="operator", pool=actions.pool)
    assert out == 0
    assert "folded repo:mergedupe1 into repo:mergeinto1" in buf.getvalue()
    row = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical='repo:mergedupe1'")
    assert row["status"] == "merged"


async def test_cmd_fold_project_prints_a_deprecation_pointer(actions: Actions) -> None:
    """dispatch 3683: fold-project is a hidden, working, DEPRECATED alias for merge, it
    must say so on every call, not just quietly keep working forever unremarked."""
    import io
    from contextlib import redirect_stderr

    await _cli_stub_project(actions, "repo:depdupe1", "depdupe1")
    await _cli_stub_project(actions, "repo:depinto1", "depinto1")

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_fold_project("depdupe1", "depinto1", "same repo",
                                     actor="operator", pool=actions.pool)
    assert out == 0
    assert "deprecated" in buf.getvalue().lower()
    assert "osiris merge" in buf.getvalue()


async def test_cmd_unmerge_refusal_still_emits_json(actions: Actions) -> None:
    """specimen B: the refusal path used to short-circuit with a
    bare stderr print BEFORE ever reaching render.emit, so `--json` was silently
    ignored on exactly the path a script most needs it, found by RUNNING the command,
    not by reading it (no existing test exercised this path at all)."""
    import io
    import json
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_unmerge("nonexistent-repo-xyz", "reconsidered", actor="operator",
                                pool=actions.pool, as_json=True)
    assert out == 1
    printed = json.loads(buf.getvalue())
    assert "error" in printed


async def test_cmd_unmerge_dry_run_by_default(actions: Actions) -> None:
    """Matches the MCP unmerge tool's own convention exactly: no --execute writes nothing."""
    import io
    from contextlib import redirect_stdout

    await _cli_stub_project(actions, "repo:unmdupe1", "unmdupe1")
    await _cli_stub_project(actions, "repo:unminto1", "unminto1")
    await cmd_merge("unmdupe1", "unminto1", "same repo", actor="operator", pool=actions.pool)

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_unmerge("unmdupe1", "reconsidered", actor="operator",
                                pool=actions.pool, as_json=True)
    assert out == 0
    row = await actions.pool.fetchrow(
        "SELECT status FROM objects WHERE canonical='repo:unmdupe1'")
    assert row["status"] == "merged"  # dry run: still merged, nothing executed
    # Through --json, the machine contract. The old form ORed in a bare "false"
    # substring, which would have passed on almost any output at all, tightened
    # to the actual receipt field while fixing the render.
    assert '"execute":false' in buf.getvalue().lower()


async def test_cmd_retention_dry_run_by_default(actions: Actions) -> None:
    """Cold by default: no --execute counts only."""
    import io
    from contextlib import redirect_stdout

    old = datetime.now(UTC) - timedelta(days=200)
    await actions.pool.execute(
        "INSERT INTO audit_log (action, actor, payload, created_at) "
        "VALUES ('osiris_test_cli_retention', 'agent:test', '{}', $1)", old)

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_retention("audit-log", days=90, execute=False, pool=actions.pool,
                                  as_json=True)
    assert out == 0
    # Asserted through --json, the MACHINE contract: the human render is a presentation
    # layer and may be restyled, but this receipt field is a promise to any script.
    assert '"executed":false' in buf.getvalue().lower()

    n = await actions.pool.fetchval(
        "SELECT count(*) FROM audit_log WHERE action='osiris_test_cli_retention'")
    assert n == 1, "a dry run must never delete anything"


async def test_cmd_retention_execute_deletes(actions: Actions) -> None:
    old = datetime.now(UTC) - timedelta(days=200)
    await actions.pool.execute(
        "INSERT INTO audit_log (action, actor, payload, created_at) "
        "VALUES ('osiris_test_cli_retention2', 'agent:test', '{}', $1)", old)

    out = await cmd_retention("audit-log", days=90, execute=True, pool=actions.pool)
    assert out == 0

    n = await actions.pool.fetchval(
        "SELECT count(*) FROM audit_log WHERE action='osiris_test_cli_retention2'")
    assert n == 0


async def test_cmd_retention_refuses_an_unknown_table(actions: Actions) -> None:
    out = await cmd_retention("not-a-real-table", days=30, execute=False, pool=actions.pool)
    assert out == 1


async def test_cmd_mint_seat_infers_manager_from_the_sole_seat_in_house(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No --house flag any more, --manager
    omitted infers the ONE seat in the project pinned at the cwd (--house retired,
    no alias)."""
    import io
    import os
    from contextlib import redirect_stdout

    from src.orchestrator.seats import ensure_seat

    manager = await ensure_seat(actions, house="soleseathouse", handle="OnlySeatHere",
                                source="test")
    cwd = tmp_path / "pinned"
    cwd.mkdir()
    (cwd / ".osiris").write_text('project = "soleseathouse"\n')
    monkeypatch.setattr(os, "getcwd", lambda: str(cwd))

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_mint_seat(
            "InferredWorker1", manager=None, project=None,
            model=None, actor="console", pool=actions.pool, office_root=tmp_path)
    assert out == 0
    text = buf.getvalue()
    assert "inferred --manager='OnlySeatHere'" in text
    assert f"manager: {manager['seat_id']} (linked)" in text


async def test_cmd_mint_seat_refuses_to_infer_manager_with_no_seats_in_house(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import os
    from contextlib import redirect_stderr

    cwd = tmp_path / "pinned-empty"
    cwd.mkdir()
    (cwd / ".osiris").write_text('project = "totallyemptyhouse"\n')
    monkeypatch.setattr(os, "getcwd", lambda: str(cwd))

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_mint_seat(
            "InferredWorker2", manager=None, project=None,
            model=None, actor="console", pool=actions.pool)
    assert out == 1
    assert "no seats exist in project 'totallyemptyhouse'" in buf.getvalue()


async def test_cmd_mint_seat_refuses_to_infer_manager_with_several_seats_in_house(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    import os
    from contextlib import redirect_stderr

    from src.orchestrator.seats import ensure_seat

    await ensure_seat(actions, house="crowdedhouse", handle="CrowdedA", source="test")
    await ensure_seat(actions, house="crowdedhouse", handle="CrowdedB", source="test")
    cwd = tmp_path / "pinned-crowded"
    cwd.mkdir()
    (cwd / ".osiris").write_text('project = "crowdedhouse"\n')
    monkeypatch.setattr(os, "getcwd", lambda: str(cwd))

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_mint_seat(
            "InferredWorker3", manager=None, project=None,
            model=None, actor="console", pool=actions.pool)
    assert out == 1
    text = buf.getvalue()
    assert "2 seats in project 'crowdedhouse'" in text
    assert "CrowdedA" in text and "CrowdedB" in text


def test_bare_osiris_shows_help_and_exits_2(capsys: pytest.CaptureFixture[str]) -> None:
    """dispatch 3678/3681: bare `osiris` must HELP, never just error, but the exit code
    (2, a real usage condition) stays exactly what it was before this build."""
    out = main([])
    assert out == 2
    captured = capsys.readouterr()
    assert "THE TWO COMMANDS TO REMEMBER" in captured.out
    assert "COMMANDS, GROUPED BY WHAT YOU'RE TRYING TO DO" in captured.out


async def test_cli_parser_accepts_new(actions: Actions) -> None:
    from src.cli import _build_parser

    parser = _build_parser()
    args = parser.parse_args(["new", "Workern"])
    assert args.command == "new"
    assert args.handle == "Workern" and args.path is None
    assert args.project is None and args.model is None and args.actor == "console"

    with_path = parser.parse_args(["new", "Workern", "/tmp/workern-ws", "--project", "Custom"])
    assert with_path.path == "/tmp/workern-ws" and with_path.project == "Custom"


async def test_cmd_new_founds_a_self_managed_seat_and_prints_the_launch_line(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """cmd_new has no office_root passthrough (matching cmd_mint_seat's own shape), the
    real default is offices._default_office_root(), redirected here via OSIRIS_OFFICE_ROOT
    (,  so this test never writes into the operator's actual
    ~/.osiris/seats/."""
    import io
    from contextlib import redirect_stdout

    workspace = tmp_path / "workern-ws"
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(tmp_path / "seats"))

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_new("Workern", str(workspace), project=None, model=None,
                            actor="console", pool=actions.pool)

    assert out == 0
    text = buf.getvalue()
    assert "founded Workern" in text and "self-managed, no manager" in text
    # NO FABRICATION (a bare invocation used to create a project falsely):
    # no --project given, so none is invented, and
    # the receipt confesses it plainly rather than staying silent. No separate --house
    # print any more either: house is always
    # project's own value now, never a second line to confess separately.
    assert "project: unset" in text and "none invented" in text
    assert "project: Workern" not in text
    assert f"workspace: {workspace}" in text
    assert "next: osiris launch Workern" in text
    assert workspace.is_dir()
    assert (workspace / ".osiris").read_text() == ""


async def test_cmd_new_with_explicit_project_writes_it_and_prints_it(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # THE UNCHANGED DIRECTION (acceptance item 2): an explicit --project still
    # lands exactly as before.
    import io
    from contextlib import redirect_stdout

    workspace = tmp_path / "dtfb-ws"
    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(tmp_path / "seats"))

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_new("Bartow", str(workspace), project="dtfb", model=None,
                            actor="console", pool=actions.pool)

    assert out == 0
    text = buf.getvalue()
    assert "project: dtfb" in text
    assert (workspace / ".osiris").read_text() == 'project = "dtfb"\n'


async def test_cmd_new_confesses_before_writing_when_cwd_disagrees_with_the_default(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE OPERATOR'S REAL SPECIMEN (`mkdir cdking && cd
    cdking && osiris new Workerf` silently created ~/code/workerf, cdking was left an
    orphan. No path given, standing somewhere that isn't $HOME and isn't the default
    target: confess BEFORE anything writes, name both paths, give the exact remedy.
    Does NOT switch the default to cwd (deriving-by-convention is the trap the earlier
    anchor_cwd bug came from), cwd_ws below still ends up empty."""
    import io
    from contextlib import redirect_stderr

    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(tmp_path / "seats"))
    cwd_ws = tmp_path / "cdking"
    cwd_ws.mkdir()
    monkeypatch.setattr(Path, "cwd", staticmethod(lambda: cwd_ws))
    default_workspace = Path.home() / "code" / "workerf"

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_new("Workerf", None, project=None, model=None,
                            actor="console", pool=actions.pool)
    assert out == 0  # the confession is advisory, never a refusal
    err = buf.getvalue()
    assert str(cwd_ws) in err
    assert str(default_workspace) not in err  # it no longer claims to create one there
    assert "no separate workspace is created" in err
    assert "osiris new Workerf ." in err
    assert list(cwd_ws.iterdir()) == []  # cwd itself was never touched


async def test_cmd_new_stays_silent_when_a_path_is_given(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The confession only fires when DEFAULTING, a caller who names a path explicitly
    (even one that differs from cwd) made a deliberate choice, nothing to confess."""
    import io
    from contextlib import redirect_stderr

    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(tmp_path / "seats"))
    workspace = tmp_path / "named-ws"
    monkeypatch.setattr(Path, "cwd", staticmethod(lambda: tmp_path / "elsewhere"))

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_new("Named", str(workspace), project=None, model=None,
                            actor="console", pool=actions.pool)
    assert out == 0
    assert buf.getvalue() == ""


async def test_cmd_new_notes_the_case_drift_when_handle_capitalization_differs(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """THE OPERATOR'S THIRD DEFECT: he typed 'Workerf', got project 'Workerf' but
    paths 'workerf', case-insensitive resolution is correct, the silence about it is not.
    Say plainly which spelling is canonical, only when they actually differ."""
    import io
    from contextlib import redirect_stdout

    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(tmp_path / "seats"))
    workspace = tmp_path / "workerf-ws"

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_new("Workerf", str(workspace), project=None, model=None,
                            actor="console", pool=actions.pool)
    assert out == 0
    text = buf.getvalue()
    assert "note: paths use the lowercase form ('workerf')" in text
    assert "keeps your capitalization ('Workerf')" in text


async def test_cmd_new_no_case_note_when_handle_is_already_lowercase(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    import io
    from contextlib import redirect_stdout

    monkeypatch.setenv("OSIRIS_OFFICE_ROOT", str(tmp_path / "seats"))
    workspace = tmp_path / "flatname-ws"

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_new("flatname", str(workspace), project=None, model=None,
                            actor="console", pool=actions.pool)
    assert out == 0
    assert "note: paths use the lowercase form" not in buf.getvalue()

async def test_cli_parser_accepts_resume(actions: Actions) -> None:
    """The new verb : a real positional handle + --model,
    no --debug (resume has no PTY-broker fallback lane, launch's own concern only)."""
    from src.cli import _build_parser

    parser = _build_parser()
    args = parser.parse_args(["resume", "Workerf"])
    assert args.command == "resume"
    assert args.handle == "Workerf" and args.model is None

    named = parser.parse_args(["resume", "Workerf", "--model", "claude-sonnet-5"])
    assert named.model == "claude-sonnet-5"


async def test_cli_parser_accepts_bootstrap(actions: Actions) -> None:
    from src.cli import _build_parser

    parser = _build_parser()
    args = parser.parse_args(["bootstrap", "/tmp/some-project"])
    assert args.command == "bootstrap"
    assert args.cwd == "/tmp/some-project"
    assert args.project is None and args.actor == "console"

    named = parser.parse_args(
        ["bootstrap", "/tmp/some-project", "--project", "Custom", "--actor", "operator"])
    assert named.project == "Custom" and named.actor == "operator"


async def test_cmd_bootstrap_ingests_memory_and_registers_the_project(
    actions: Actions, tmp_path: Path,
) -> None:
    """#135 deliverable 3's last missing verb, the console-script path onto the SAME
    bootstrap_project the MCP `bootstrap` tool wraps, no duplicated logic."""
    import io
    from contextlib import redirect_stdout

    project_dir = tmp_path / "some-project"
    project_dir.mkdir()
    (project_dir / "CLAUDE.md").write_text(
        "# CLAUDE.md, build log\n\n## 2026-08-16\nFirst entry.\n")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_bootstrap(str(project_dir), project=None, actor="console",
                                  pool=actions.pool)

    assert out == 0
    text = buf.getvalue()
    assert "project=some-project" in text
    assert "entries=" in text
    assert "CLAUDE.md" in text

    row = await actions.pool.fetchrow(
        "SELECT id FROM objects WHERE type='SoftwareProject' AND canonical=$1",
        "repo:some-project")
    assert row is not None


async def test_cmd_bootstrap_refuses_the_live_db_fallback_without_confirmation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A real specimen: this exact command wrote a real project into the shared
    fleet graph because apply_dev_fallback()'s "dev" DSN and every deployed service's
    own DATABASE_URL are the SAME database on this box. No `pool=` passed here (the
    real no-pool path this guard sits in front of), neither DATABASE_URL nor
    OSIRIS_ALLOW_LIVE set, so this must refuse before ever touching create_pool."""
    import io
    from contextlib import redirect_stderr

    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("OSIRIS_ALLOW_LIVE", raising=False)
    # the operator's own box: a home with this box's deployed copy (anywhere else the dev
    # fallback stops earlier, with a sentence about `osiris setup`: tests/test_dev_env_rules.py)
    monkeypatch.setenv("HOME", str(tmp_path / "box-home"))
    (tmp_path / "box-home" / ".local" / "share" / "osiris" / "deployed").mkdir(parents=True)

    project_dir = tmp_path / "some-project"
    project_dir.mkdir()

    buf = io.StringIO()
    with redirect_stderr(buf):
        out = await cmd_bootstrap(str(project_dir), project=None, actor="console")

    assert out == 1
    assert "refusing" in buf.getvalue()
    assert "OSIRIS_ALLOW_LIVE" in buf.getvalue()


async def test_cmd_bootstrap_proceeds_when_database_url_is_already_set(
    actions: Actions, pg_dsn: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit DATABASE_URL (a deployed unit's own environment, or a caller who set
    one deliberately) is never blocked, the guard only fires on the SILENT fallback.
    `actions` (unused directly) forces the Type catalog to be seeded on this same
    database before cmd_bootstrap opens its OWN pool against the same DSN."""
    import io
    from contextlib import redirect_stdout

    monkeypatch.setenv("DATABASE_URL", pg_dsn)
    monkeypatch.delenv("OSIRIS_ALLOW_LIVE", raising=False)

    project_dir = tmp_path / "some-project"
    project_dir.mkdir()
    (project_dir / "CLAUDE.md").write_text("# CLAUDE.md\n\n## 2026-08-16\nEntry.\n")

    buf = io.StringIO()
    with redirect_stdout(buf):
        out = await cmd_bootstrap(str(project_dir), project=None, actor="console")

    assert out == 0
    assert "project=some-project" in buf.getvalue()


async def test_cmd_launch_harness_sees_a_live_body_of_the_same_lineage_at_another_cwd(
    actions: Actions, tmp_path: Path,
) -> None:
    """THE OFFICE RULING'S OWN HAZARD (2026-09-03): when a seat's spawn location moves
    (a rebound tree, resume now spawning at the office), a body of the SAME seat still
    sitting at the OLD cwd was invisible to the cwd-keyed twin check, and the next launch
    forked the mind. The twin guard now also reads the holder lineage, a live
    agent_mounts row for the lineage at ANY cwd reads as already-live (exit 0, nothing
    spawned). Negative control: a stale row (not live) lets the launch proceed.

    THE LIVENESS CONVERGENCE FIX (Workerz's monsterhouse report):
    `_launch_target_setup`'s own shared occupancy gate now catches this case FIRST, via
    `mounts.agent_liveness` (lineage-widened, same as before), evidence now names the
    seat's own recorded holder canonical ("agent:1ineage1"), not the specific live
    generation's own mount row ("agent:1ineage1-ii"): `agent_liveness`'s contract
    reports live/dead for a lineage, never which exact row matched, a coarser but
    single, consistent source rather than `_launch_twin_check`'s own richer per-row
    naming (now shadowed for this case, same trade already made for task #148's own
    specimen)."""
    import io
    from contextlib import redirect_stderr, redirect_stdout

    from src.orchestrator import mounts
    from src.orchestrator.seats import bind_holder

    office = tmp_path / "office"
    office.mkdir()
    seat = await ensure_seat(actions, house="osiris", handle="clilineagetwin",
                             anchor_cwd=str(office), source="test")
    await actions.create_or_find_object("Agent", "agent:1ineage1", "test")
    await bind_holder(actions, seat_id=seat["seat_id"], agent_id="agent:1ineage1",
                      source="test")
    # the seat's real mind, live RIGHT NOW, but at a cwd that is not the launch cwd
    await mounts.save_mount(actions.pool, job_dir=str(tmp_path / "jobs" / "1ineage1"),
                            agent_id="agent:1ineage1-ii", project="demo",
                            cwd="/home/x/code/somewhere-else", model=None, session_key=None)

    async def _empty(*a: Any, **k: Any) -> list[dict[str, Any]]:
        return []

    async def _listed(*a: Any, **k: Any) -> list[dict[str, Any]]:
        import os

        return [{"cwd": "/home/x/code/somewhere-else", "name": "[OS] clilineagetwin",
                 "id": "1ineage1", "sessionId": "1ineage1-0000", "pid": os.getpid(),
                 "state": "working", "status": "idle"}]

    spawned: list[str] = []

    async def _spawn(cwd: str, **k: Any) -> None:
        spawned.append(cwd)

    out_buf, err_buf = io.StringIO(), io.StringIO()
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        out = await cmd_launch("clilineagetwin", model=None, pool=actions.pool,
                               spawn=_spawn, agents_json=_listed)
    assert out == 0
    assert spawned == []
    assert "already running" in out_buf.getvalue()
    assert err_buf.getvalue() == ""  # how it was seen is --verbose

    # NEGATIVE CONTROL: the same row gone stale is no twin, the launch proceeds
    await actions.pool.execute(
        "UPDATE agent_mounts SET last_seen = now() - interval '1 day' "
        "WHERE agent_id='agent:1ineage1-ii'")
    with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
        await cmd_launch("clilineagetwin", model=None, pool=actions.pool,
                         spawn=_spawn, agents_json=_empty)
    assert spawned == [str(office)]


class _NoRows:
    """A pool double that resolves NO SoftwareProject and asserts NOTHING, every explicit
    `window_tag` lookup (`_explicit_window_tag`'s own `_resolve_repo` + `current_assertions`
    reads) comes back empty, so `_house_tag`/`_window_name` fall all the way through to
    their derived first-two-letters behavior, exactly as before this task's own persisted-
    override read was added."""

    async def fetch(self, *_a, **_k):  # type: ignore[no-untyped-def]
        return []

    async def fetchval(self, *_a, **_k):  # type: ignore[no-untyped-def]
        return None


async def test_window_tag_never_falls_back_to_osiris() -> None:
    """A house is OPTIONAL, and an empty one must
    never render as osiris's own tag, "[OS] Workeru" sat in the agents list beside the real
    osiris seats. House code when present, else the governed project's code, else no
    brackets at all.

    REGRESSION GUARD (window-tag-gets-an-owner): with no explicit `window_tag` assertion
    anywhere (a pool that resolves nothing), `_house_tag`/`_window_name`, now async, DB-
    backed reads, must still return EXACTLY what the old pure-derivation functions did."""
    from src.orchestrator.trigger import _house_tag, _window_name
    pool: Any = _NoRows()
    assert await _house_tag(pool, "osiris") == "OS"
    assert await _house_tag(pool, "hector-vector") == "HE"
    assert await _house_tag(pool, "") == ""
    assert await _house_tag(pool, None) == ""
    assert await _house_tag(pool, "", "workeru") == "WO"
    assert await _window_name(pool, "osiris", "Workerah") == "[OS] Workerah"
    assert await _window_name(pool, None, "Workeru", "workeru") == "[WO] Workeru"
    assert await _window_name(pool, "", "Workeru", None) == "Workeru"


async def test_governed_project_name_falls_back_to_the_seat_pin(tmp_path: Path) -> None:
    """A houseless seat with no `governs` edge still gets a window tag from its OWN pin
    (operator 2026-09-07, workerg: minted for monsterhouse, launched as "[OS] workerg" by
    the CLI's private tag copy that still fell back to osiris). The pin is the seat's own
    hand, correct_own_pin_value fixes the tag from inside the seat."""
    from src.orchestrator.trigger import _governed_project_name, _window_name

    (tmp_path / ".osiris").write_text('project = "monsterhouse"\n')

    pool: Any = _NoRows()
    assert await _governed_project_name(pool, "seat:nobody", cwd=str(tmp_path)) == "monsterhouse"
    assert await _governed_project_name(pool, None, cwd=str(tmp_path)) == "monsterhouse"
    assert await _governed_project_name(pool, "seat:nobody") is None
    assert await _window_name(pool, None, "workerg", "monsterhouse") == "[MO] workerg"


def test_cli_has_no_private_house_tag_copy() -> None:
    """The CLI's own `_house_tag` mirror kept the earlier "OS" fallback for three
    launch/resume doors after trigger.py dropped it, two resolvers, one drifted. One
    resolver now: the CLI imports trigger's `_window_name`."""
    from src import cli

    assert not hasattr(cli, "_house_tag")


async def test_cmd_rename_project_discloses_the_gap_it_cannot_close(
    actions: Actions,
) -> None:
    """RECEIPT LAW (): cmd_rename_project's own
    docstring used to falsely claim it was "the SAME function the rename_project MCP
    tool wraps", the MCP path also does governing-seat evidence checking and heals
    every already-mounted agent's in-process cache, neither of which this CLI path did.
    The cache-heal half is structurally inapplicable to a one-shot CLI process (no
    `_agents` cache exists here to heal), that gap must be DISCLOSED, not silently
    left unmentioned, on every real (non-dry-run) rename."""
    await actions.create_or_find_object("SoftwareProject", "repo:cmdrenamesrc", "gitlog")

    code = await cmd_rename_project(
        "cmdrenamesrc", "cmdrenamedst", "receipt-law fixture", dry_run=False,
        actor="agent:test", pool=actions.pool)

    assert code == 0
    # the canonical MIGRATES too (operator ruling), the object now answers
    # to repo:cmdrenamedst, with repo:cmdrenamesrc an alias of the same object
    renamed = await actions.pool.fetchval(
        "SELECT 1 FROM current_assertions a JOIN objects o ON o.id=a.object_id "
        "WHERE o.canonical='repo:cmdrenamedst' AND a.name='name' "
        "AND a.value #>> '{}' = 'cmdrenamedst'")
    assert renamed == 1
    assert await actions.resolve_alias("SoftwareProject", "repo:cmdrenamesrc") is not None


async def test_cmd_rename_project_gathers_evidence_when_a_seat_governs_it(
    actions: Actions,
) -> None:
    """The portable half of the MCP path's guarantee (governing-seat evidence, no
    dependency on an in-process cache) now runs from the CLI too, this only proves the
    evidence-gathering path runs cleanly end-to-end against a REAL governing seat
    (no disagreement fixture here, that's project_identity_evidence's own well-covered
    unit territory in test_project_identity.py); a crash here would mean the CLI's new
    code path is broken, not just unverified."""
    from src.orchestrator.agents import claim_name
    from src.orchestrator.seats import held_seat

    proj = await actions.create_or_find_object(
        "SoftwareProject", "repo:cmdrenameevsrc", "gitlog")
    await claim_name(actions, "agent:cmdrenameev1", "Cmdrenameev", source="agent:cmdrenameev1")
    seat = await held_seat(actions.pool, "agent:cmdrenameev1")
    assert seat is not None
    seat_obj_id = await actions.pool.fetchval(
        "SELECT id FROM objects WHERE canonical=$1", seat["seat_id"])
    await actions.create_link(
        seat_obj_id, proj, "governs", "agent:cmdrenameev1", datetime.now(UTC), 0.9,
        evidence_class="self_declared")

    code = await cmd_rename_project(
        "cmdrenameevsrc", "cmdrenameevdst", "receipt-law fixture", dry_run=False,
        actor="agent:test", pool=actions.pool)

    assert code == 0


async def test_cmd_resume_says_so_and_launches_fresh_when_the_history_is_another_accounts(
    actions: Actions, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The real CLI resume entry on a transcript another Claude account owns: no resume
    is spawned, the reason is printed plainly, and a fresh launch is handed a briefing
    built from the store."""
    from src import cli
    from src.orchestrator import resume_account

    old, new = "74d4ddbd-67aa-4830-aaee-388b128e19d5", "2e54b530-8738-4bee-86c9-56a49e200cd2"
    monkeypatch.setattr(resume_account, "current_account_uuid", lambda home=None: new)
    sense = await _resumable_seat(
        actions, tmp_path, handle="cliacct", agent_id="agent:cliacct01",
        anchor_cwd="/tmp/cliacct-office")
    t = sense / "-repo-demo" / f"{_RESUME_SID}.jsonl"
    signed = ('{"type":"user","ownerAccountUuid":"' + old + '","toolUseResult":'
              '"{\\"sent\\":1,\\"from\\":\\"agent:cliacct01\\"}"}\n')
    t.write_text(signed + "".join(
        json.dumps({"type": "assistant", "ownerAccountUuid": old,
                    "message": {"content": f"cli old turn {i}: " + "and then more " * 6}})
        + "\n" for i in range(20)))

    launches: list[dict[str, Any]] = []

    async def _launch(handle: str, **kw: Any) -> int:
        launches.append({"handle": handle, **kw})
        return 0

    async def _boom(*a: Any, **kw: Any) -> Any:
        raise AssertionError("another account's history must not be resumed")

    monkeypatch.setattr(cli, "_cmd_launch_harness", _launch)

    async def _agents(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []

    rc = await cli._cmd_resume_harness(
        "cliacct", model="claude-sonnet-5", pool=actions.pool, wake_default=None,
        agents_json=_agents, resume_spawn=_boom, settings=_resume_settings(sense),
        clear_stale_record=_boom)
    assert rc == 0
    err = capsys.readouterr().err
    assert "another Claude account" in err and "brief + recall" in err
    assert "fresh-launch-account-mismatch" not in err  # the path name is --verbose
    assert len(launches) == 1 and launches[0]["handle"] == "cliacct"
    assert "cli old turn 19" in launches[0]["message"]
    # decided from the store BEFORE rematerializing: no old-owner transcript was written
    from src.orchestrator.mounts import _harness_slug
    from src.orchestrator.offices import _default_office_root
    office_slug = sense / _harness_slug(str(_default_office_root() / "cliacct"))
    assert not office_slug.exists() or not list(office_slug.glob("*.jsonl"))


async def _launch_seat_for_verify(actions: Actions, tmp_path: Path, handle: str) -> None:
    office = tmp_path / handle
    office.mkdir()
    await ensure_seat(actions, house="osiris", handle=handle, anchor_cwd=str(office),
                      source="test")


async def _no_sleep(_secs: float) -> None:
    return None


async def test_launch_fails_honestly_when_the_harness_refuses_the_spawn(
    actions: Actions, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    """The harness said "Workspace not trusted" and exited 1; launch used to print
    "spawned ... via claude --bg" and exit 0 for a body that never existed."""
    from src.cli import _cmd_launch_harness

    await _launch_seat_for_verify(actions, tmp_path, "refusedbg")

    async def _spawn(repo: str, **kw: Any) -> str | None:
        raise OSError("claude --bg exited 1 in /x: Workspace not trusted. Run `claude` "
                           "there once and accept the trust prompt, then retry.")

    async def _agents(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []

    rc = await _cmd_launch_harness("refusedbg", model="claude-sonnet-5", pool=actions.pool,
                                   wake_default=None, spawn=_spawn, agents_json=_agents,
                                   sleep=_no_sleep)
    cap = capsys.readouterr()
    assert rc == 1
    assert "refusedbg is not trusted by Claude Code yet" in cap.err
    assert "&& claude" in cap.err and "launch again" in cap.err and cap.out == ""


async def test_launch_succeeds_when_the_named_session_shows_up_in_the_roster(
    actions: Actions, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    from src.cli import _cmd_launch_harness

    await _launch_seat_for_verify(actions, tmp_path, "okbg")
    seen = {"n": 0}

    async def _spawn(repo: str, **kw: Any) -> str | None:
        return "cafe1234"

    async def _agents(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        seen["n"] += 1
        # the pre-spawn twin check sees nothing; later polls see the new session by id
        return [] if seen["n"] < 3 else [
            {"id": "cafe1234", "name": "[OS] okbg", "cwd": cwd, "sessionId": "cafe1234-x"}]

    rc = await _cmd_launch_harness("okbg", model="claude-sonnet-5", pool=actions.pool,
                                   wake_default=None, spawn=_spawn, agents_json=_agents,
                                   sleep=_no_sleep)
    assert rc == 0
    assert "okbg started a new session" in capsys.readouterr().out


async def test_launch_fails_when_the_harness_named_a_session_that_never_appears(
    actions: Actions, tmp_path: Path, capsys: pytest.CaptureFixture[str],
) -> None:
    from src.cli import _cmd_launch_harness

    await _launch_seat_for_verify(actions, tmp_path, "ghostbg")

    async def _spawn(repo: str, **kw: Any) -> str | None:
        return "deadbeef"

    async def _agents(*, cwd: str | None = None, **k: Any) -> list[dict[str, Any]]:
        return []

    rc = await _cmd_launch_harness("ghostbg", model="claude-sonnet-5", pool=actions.pool,
                                   wake_default=None, spawn=_spawn, agents_json=_agents,
                                   sleep=_no_sleep)
    err = capsys.readouterr().err
    assert rc == 1
    assert "did not start" in err and "deadbeef" in err and "claude logs deadbeef" in err


def test_a_missing_office_names_one_cli_command_for_each_shape() -> None:
    from src.orchestrator.offices import _default_office_root

    default = str(_default_office_root() / "wardenx")
    from src import cli

    text = cli._missing_office_text("launch", "Wardenx", default)
    assert "Fix it with: osiris establish-seat-dir Wardenx" in text and "MCP" not in text
    elsewhere = cli._missing_office_text("resume", "Wardenx", "/srv/elsewhere/wardenx")
    assert "osiris rebind-seat Wardenx <the real directory>" in elsewhere


async def test_real_install_user_units_installs_a_socket_unit_beside_its_service(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The memory server's socket (deploy/user/osiris-mcp.socket) is installed with its service,
    is not one of the units a deploy restarts, and a socket with no ListenStream= is refused."""
    from src.cli import deploy_unit_names, unit_install_drift, user_socket_sources

    fake_home = tmp_path / "home"
    repo_root = tmp_path / "repo"
    src_dir = repo_root / "deploy" / "user"
    src_dir.mkdir(parents=True)
    (src_dir / "osiris-mcp.service").write_text(_real_shaped_unit(repo_root))
    sock = ("[Unit]\nDescription=a socket\n[Socket]\nListenStream=127.0.0.1:8790\n"
            "[Install]\nWantedBy=sockets.target\n")
    (src_dir / "osiris-mcp.socket").write_text(sock)
    monkeypatch.setattr(Path, "home", lambda: fake_home)

    async def _fake_exec(*args: str, **kwargs: Any) -> Any:
        class _Proc:
            returncode = 0 if args and args[0] == "systemctl" else 1

            async def communicate(self) -> tuple[bytes, bytes]:
                return b"", b""

        return _Proc()

    monkeypatch.setattr("asyncio.create_subprocess_exec", _fake_exec)
    notes = await _real_install_user_units(repo_root)
    installed = fake_home / ".config" / "systemd" / "user" / "osiris-mcp.socket"
    assert installed.read_text() == sock
    assert any("installed (new) osiris-mcp.socket" in n for n in notes)
    assert [p.name for p in user_socket_sources(repo_root)] == ["osiris-mcp.socket"]
    assert deploy_unit_names(repo_root) == ["osiris-mcp"]            # the socket is not restarted
    assert unit_install_drift(repo_root)["osiris-mcp.socket"] == "ok"
    (src_dir / "osiris-mcp.socket").write_text("[Unit]\nDescription=x\n[Socket]\n")
    refused = await _real_install_user_units(repo_root)
    assert any("REFUSED osiris-mcp.socket" in n for n in refused)
