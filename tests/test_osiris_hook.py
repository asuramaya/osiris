"""scripts/osiris_hook.py: the unified, stdlib-only hook client (the hook migration).
This file proves the pieces this session's parity audit found genuinely missing before
the port: the `stop_hook_active` loop guard, the swap confession (ported verbatim from
osiris_stophook.py's own `_swap_confession`), and that `_fire_stage_a` is actually called
on every ALLOW path and never on a BLOCKED one (confessing "stopping" on a path that ends
up blocked would be a lie, the same rule the original `_stage_a` follows).
Pure/no-DB throughout: `_post` is monkeypatched, never a real HTTP round trip."""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import scripts.osiris_hook as osiris_hook
from scripts.osiris_hook import (
    ALARM_PCT,
    HARD_ALARM_PCT,
    _cmd_precompact,
    _cmd_read,
    _cmd_settle_gate,
    _cmd_stop,
    _fire_stage_a,
    _implies_an_act,
    _parse_slash_read,
    _swap_confession,
)

_HOOK_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "osiris_hook.py"


def _run_anchor(payload: dict[str, object], env: dict[str, str] | None = None) -> dict[str, object]:
    out = subprocess.run([sys.executable, str(_HOOK_SCRIPT), "anchor"],
                         input=json.dumps(payload), capture_output=True, text=True,
                         check=False, env=env)
    return dict(json.loads(out.stdout)) if out.stdout.strip() else {}


def _write_transcript(path: Path, *entries: dict) -> None:
    path.write_text("\n".join(json.dumps(e) for e in entries) + "\n")


# --- the ONE authority: ALARM_PCT/HARD_ALARM_PCT come from context_lens, never a second,
# independently-drifting pair of literals in this stdlib-only file ------------------------

def test_alarm_thresholds_match_the_one_authority() -> None:
    from src.orchestrator.context_lens import ALARM_PCT as _A
    from src.orchestrator.context_lens import HARD_ALARM_PCT as _H

    assert ALARM_PCT == _A == 60
    assert HARD_ALARM_PCT == _H == 85


# --- stop_hook_active: never loop on unsettleable mail -----------------------------------

def test_stop_hook_active_never_re_blocks(monkeypatch: Any, tmp_path: Path) -> None:
    """The exact loop-guard the pre-port main() had (`if payload.get("stop_hook_active")`)
    and the new _cmd_stop was missing entirely before this fix: a session that already
    forced a continuation once this turn must always be allowed to stop, even with mail
    still waiting (already announced) or a swap unconfessed."""
    monkeypatch.setenv("HOME", str(tmp_path))
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: calls.append(data))
    assert _cmd_stop({"session_id": "abcdefgh", "stop_hook_active": True}) == 0
    # the courtesy ping still fires after the (empty) mail check
    assert [c["phase"] for c in calls] == ["deliverable", "stage_a"]


def _mail(ids: list[int]) -> dict[str, Any]:
    return {"result": {"n": len(ids), "bands": {"ask": len(ids), "fyi": 0},
                       "senders": ["agent:thoth"], "project": "osiris", "blocking_ids": ids}}


def test_an_ask_that_arrives_during_a_forced_continuation_still_blocks_once(
    monkeypatch: Any, tmp_path: Path, capsys: Any,
) -> None:
    """THE MID-TURN LOSS: send() tells the sender 'mid-turn: its own turn's end surfaces the
    DM'. The turn's first Stop was blocked for other reasons, so the continuation's Stop
    arrives with stop_hook_active and used to return before looking at mail at all: an ask
    that landed during the continuation was never announced and the worker went idle."""
    monkeypatch.setenv("HOME", str(tmp_path))
    state = {"mail": _mail([10])}
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: (
        state["mail"] if data["phase"] == "deliverable" else None))
    # first Stop: ask 10 is announced and blocks
    assert _cmd_stop({"session_id": "abcdefgh"}) == 0
    assert json.loads(capsys.readouterr().out)["decision"] == "block"
    # the continuation stops again with 10 still unsettled: the loop guard holds
    assert _cmd_stop({"session_id": "abcdefgh", "stop_hook_active": True}) == 0
    assert capsys.readouterr().out == ""
    # a new ask 11 landed during the continuation: it blocks, exactly once
    state["mail"] = _mail([10, 11])
    assert _cmd_stop({"session_id": "abcdefgh", "stop_hook_active": True}) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["decision"] == "block" and "1 deliverable message" in out["reason"]
    assert _cmd_stop({"session_id": "abcdefgh", "stop_hook_active": True}) == 0
    assert capsys.readouterr().out == ""


def test_no_session_id_is_a_clean_noop(monkeypatch: Any) -> None:
    def _unreachable(*a: Any, **k: Any) -> None:
        raise AssertionError("must never POST with no session_id")

    monkeypatch.setattr(osiris_hook, "_post", _unreachable)
    assert _cmd_stop({}) == 0


# --- the swap confession: pure, local, no DB, ONE per change -----------------------------

def _entry(model: str, content: str = "ok") -> dict[str, Any]:
    return {"type": "assistant", "isSidechain": False,
            "message": {"model": model, "content": content}}


def test_swap_confession_fires_on_a_real_mid_session_model_change(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    t = tmp_path / "t.jsonl"
    _write_transcript(t, _entry("claude-fable-5"), _entry("claude-opus-5"))
    hook = {"transcript_path": str(t), "session_id": "aaaahook1"}
    reason = _swap_confession(hook)
    assert reason is not None
    assert "claude-fable-5 -> claude-opus-5" in reason


def test_swap_confession_only_fires_once_per_pair(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    t = tmp_path / "t.jsonl"
    _write_transcript(t, _entry("claude-fable-5"), _entry("claude-opus-5"))
    hook = {"transcript_path": str(t), "session_id": "bbbbhook2"}
    assert _swap_confession(hook) is not None
    assert _swap_confession(hook) is None  # already confessed, same pair


def test_swap_confession_ignores_a_1m_variant_suffix(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    """Bracket variants ([1m]) are the SAME weights, never a swap."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    t = tmp_path / "t.jsonl"
    _write_transcript(t, _entry("claude-opus-5[1m]"), _entry("claude-opus-5"))
    hook = {"transcript_path": str(t), "session_id": "ccccchook3"}
    assert _swap_confession(hook) is None


def test_swap_confession_ignores_a_synthetic_tail_line(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    t = tmp_path / "t.jsonl"
    _write_transcript(t, _entry("claude-fable-5"), _entry("<synthetic>"))
    hook = {"transcript_path": str(t), "session_id": "ddddhook4"}
    assert _swap_confession(hook) is None


def test_swap_confession_none_with_no_change(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    t = tmp_path / "t.jsonl"
    _write_transcript(t, _entry("claude-sonnet-5"), _entry("claude-sonnet-5"))
    hook = {"transcript_path": str(t), "session_id": "eeeehook5"}
    assert _swap_confession(hook) is None


def test_swap_confession_none_when_transcript_missing_or_session_short() -> None:
    assert _swap_confession({}) is None
    assert _swap_confession({"transcript_path": "/nope", "session_id": "short"}) is None


# --- _cmd_stop's overall ordering: identity outranks mail, stage_a fires only on ALLOW ---

def test_swap_confession_blocks_before_any_mail_check(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    t = tmp_path / "t.jsonl"
    _write_transcript(t, _entry("claude-fable-5"), _entry("claude-opus-5"))

    def _unreachable(*a: Any, **k: Any) -> None:
        raise AssertionError("must never reach the mail check once a swap is confessed")

    monkeypatch.setattr(osiris_hook, "_post", _unreachable)
    out = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    rc = _cmd_stop({"session_id": "ffffhook6", "transcript_path": str(t)})
    # Stop/SubagentStop hooks ONLY block on exit code 2 (per the earlier parity proof);
    # the old, live osiris_stophook.py never used exit codes at all: it prints the JSON
    # decision to stdout and exits 0.
    assert rc == 0
    assert json.loads(out[0])["decision"] == "block"


def test_stage_a_never_fires_when_mail_blocks_the_stop(monkeypatch: Any) -> None:
    calls: list[dict[str, Any]] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        calls.append(data)
        if data["phase"] == "deliverable":
            return {"result": {"n": 1, "senders": ["agent:x"], "window": None, "bands": {}}}
        raise AssertionError("must not reach stage_a on a blocked stop")

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    out = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    rc = _cmd_stop({"session_id": "mailblock1", "cwd": "/x"})
    assert rc == 0
    decision = json.loads(out[0])
    assert decision["decision"] == "block"
    assert "agent:x" in decision["reason"]
    assert [c["phase"] for c in calls] == ["deliverable"]  # never got to stage_a


def test_pure_fyi_mail_never_blocks_the_stop(monkeypatch: Any) -> None:
    """The stop-block is reserved for grade='ask' (plus ungraded): an fyi that the send
    grammar already promises "never wakes anyone" must not still interrupt a live turn.
    n=2, both counted in bands['fyi'] -> blocking=0 -> stop proceeds to stage_a, same as
    a clean inbox."""
    calls: list[dict[str, Any]] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        calls.append(data)
        if data["phase"] == "deliverable":
            return {"result": {"n": 2, "senders": ["agent:x"], "window": 200000,
                               "bands": {"ask": 0, "fyi": 2}}}
        return {"result": "ok"}

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    rc = _cmd_stop({"session_id": "fyionly1", "cwd": "/x"})
    assert rc == 0
    assert [c["phase"] for c in calls] == ["deliverable", "stage_a"]  # never blocked


def test_an_ask_still_blocks_alongside_a_non_blocking_fyi(monkeypatch: Any) -> None:
    """A mixed inbox (1 ask, 1 fyi) still blocks: the ask carries the debt, the fyi
    rides along in the message text but is never counted toward it."""
    out = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        if data["phase"] == "deliverable":
            return {"result": {"n": 2, "senders": ["agent:x"], "window": None,
                               "bands": {"ask": 1, "fyi": 1}}}
        raise AssertionError("must not reach stage_a on a blocked stop")

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    rc = _cmd_stop({"session_id": "mixedask1", "cwd": "/x"})
    assert rc == 0
    decision = json.loads(out[0])
    assert decision["decision"] == "block"
    assert "1 deliverable" in decision["reason"]  # blocking count excludes the fyi
    assert "ask(s) something of you" in decision["reason"]


def test_ungraded_mail_still_blocks_never_guessed_as_fyi(monkeypatch: Any) -> None:
    """Ungraded mail is never assumed to be fyi. n=1 with an empty bands
    dict (ungraded, unscored) must still block: blocking = n - bands.get('fyi', 0) = 1."""
    out = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        if data["phase"] == "deliverable":
            return {"result": {"n": 1, "senders": ["agent:y"], "window": None, "bands": {}}}
        raise AssertionError("must not reach stage_a on a blocked stop")

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    rc = _cmd_stop({"session_id": "ungraded1", "cwd": "/x"})
    assert rc == 0
    assert json.loads(out[0])["decision"] == "block"


def test_stale_obligations_block_the_stop_named_not_counted(monkeypatch: Any) -> None:
    """No-regrow hygiene: a stale-after obligation blocks Stop with the same severity
    an ask message does, and NAMES it: never a bare count."""
    out: list[str] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        if data["phase"] == "deliverable":
            return {"result": {"n": 0, "senders": [], "window": None, "bands": {},
                               "stale_obligations": [
                                   {"id": "abc12345", "summary": "a duty gone quiet",
                                    "stale_days": 3}]}}
        raise AssertionError("must not reach stage_a when an obligation is stale")

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    rc = _cmd_stop({"session_id": "staleblock1", "cwd": "/x"})
    assert rc == 0
    decision = json.loads(out[0])
    assert decision["decision"] == "block"
    assert "abc12345" in decision["reason"]
    assert "a duty gone quiet" in decision["reason"]


def test_stale_obligations_never_fire_when_mail_already_blocks(monkeypatch: Any) -> None:
    """The mail gate is checked first: a caller already blocked on mail never sees a
    second, competing block for the same turn."""
    calls: list[dict[str, Any]] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        calls.append(data)
        if data["phase"] == "deliverable":
            return {"result": {"n": 1, "senders": ["agent:x"], "window": None, "bands": {},
                               "stale_obligations": [
                                   {"id": "def67890", "summary": "irrelevant here",
                                    "stale_days": 1}]}}
        raise AssertionError("must not reach stage_a on a blocked stop")

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    out: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    rc = _cmd_stop({"session_id": "mailfirst1", "cwd": "/x"})
    assert rc == 0
    decision = json.loads(out[0])
    assert "def67890" not in decision["reason"]  # the mail block fired instead
    assert [c["phase"] for c in calls] == ["deliverable"]


def test_stage_a_fires_on_a_clean_allowed_stop(monkeypatch: Any) -> None:
    calls: list[dict[str, Any]] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        calls.append(data)
        if data["phase"] == "deliverable":
            return {"result": {"n": 0, "senders": [], "window": 200000, "bands": {}}}
        return {"result": "ok"}

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    rc = _cmd_stop({"session_id": "allowok1", "cwd": "/x"})  # no transcript -> pct is None
    assert rc == 0
    phases = [c["phase"] for c in calls]
    assert phases == ["deliverable", "stage_a"]


# --- the offload gate: ONE AUTHORITY + the assumed-window safety rule --------------------
# Found in the retirement's own parity proof: the stub used here reimplemented context
# occupancy by hand (no `window_assumed` concept at all) instead of delegating to
# context_lens.last_usage/occupancy/window_for, the SAME authority osiris_stophook.py's own
# `_offload_pct` already uses. A hand-rolled guess ("200000 or 1000000") that never tracks
# whether it guessed can alarm exactly where the live script's own safety rule forbids it:
# never on an unknown or assumed window.

def test_offload_pct_delegates_to_the_context_lens_authority(tmp_path: Path) -> None:
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({
        "type": "assistant",
        "message": {"model": "claude-sonnet-5", "usage": {"input_tokens": 180000}},
    }) + "\n")
    pct, assumed = osiris_hook._offload_pct(
        {"transcript_path": str(t)}, window_hint=200000)
    assert pct == 90
    assert assumed is False


def test_offload_pct_never_asserts_a_window_it_assumed(tmp_path: Path) -> None:
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({
        "type": "assistant",
        "message": {"model": "claude-sonnet-5", "usage": {"input_tokens": 50000}},
    }) + "\n")
    pct, assumed = osiris_hook._offload_pct({"transcript_path": str(t)}, window_hint=None)
    assert assumed is True  # no harness-stamped window and no [1m] tag: a guess, flagged


def test_offload_pct_none_with_no_transcript() -> None:
    assert osiris_hook._offload_pct({}, window_hint=200000) == (None, True)


def test_cmd_stop_never_blocks_on_an_assumed_window(monkeypatch: Any, tmp_path: Path) -> None:
    """Even a HIGH guessed pct must never trigger the offload block: assumed=True short-
    circuits before ALARM_PCT is even consulted, matching osiris_stophook.py's own rule."""
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({
        "type": "assistant",
        "message": {"model": "claude-sonnet-5", "usage": {"input_tokens": 190000}},
    }) + "\n")
    calls: list[dict[str, Any]] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        calls.append(data)
        if data["phase"] == "deliverable":
            return {"result": {"n": 0, "senders": [], "window": None, "bands": {}}}
        if data["phase"] == "offload":
            raise AssertionError("must never reach the offload phase on an assumed window")
        return None  # stage_a: fire-and-forget, expected on this allow path

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    out = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    rc = osiris_hook._cmd_stop({"session_id": "assumedwin1", "cwd": "/x",
                                "transcript_path": str(t)})
    assert rc == 0
    assert not out  # never printed a block decision
    assert [c["phase"] for c in calls] == ["deliverable", "stage_a"]


def test_missing_boxes_delegates_to_the_settle_authority() -> None:
    """ONE AUTHORITY: this used to carry its own friendlier name_map,
    drifting from src.orchestrator.settle.missing_boxes, the same pure function /settle's
    own confirm step and osiris_stophook.py's own offload verdict already share."""
    from src.orchestrator.settle import missing_boxes

    boxes = {"decisions": False, "open_threads": True, "charter_md": None}
    assert osiris_hook._missing_boxes(boxes) == missing_boxes(boxes)


def test_cmd_stop_offload_block_uses_the_decision_json_protocol_not_exit_1(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """Stop/SubagentStop hooks ONLY block on exit code 2 (per the earlier parity proof,
    verified against Claude Code's own hooks reference); exit 1 is a non-blocking error,
    the stop proceeds anyway, silently. The proven, live osiris_stophook.py never used exit
    codes for this: it prints {"decision": "block", "reason": ...} to stdout and exits 0."""
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({
        "type": "assistant",
        "message": {"model": "claude-sonnet-5", "usage": {"input_tokens": 180000}},
    }) + "\n")

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        if data["phase"] == "deliverable":
            return {"result": {"n": 0, "senders": [], "window": 200000, "bands": {}}}
        return {"result": {"decisions": False}}

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    out = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    rc = osiris_hook._cmd_stop({"session_id": "exitcodecheck1", "cwd": "/x",
                                "transcript_path": str(t)})
    assert rc == 0
    decision = json.loads(out[0])
    assert decision["decision"] == "block"


def test_fire_stage_a_posts_the_expected_shape(monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> None:
        captured["url"] = url
        captured["data"] = data
        captured["timeout"] = timeout

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    _fire_stage_a({"session_id": "x"}, "x", "/cwd", pct=42)
    assert captured["data"]["phase"] == "stage_a"
    assert captured["data"]["pct"] == 42
    assert captured["data"]["payload"] == {"session_id": "x"}
    assert captured["url"] == osiris_hook._URLS["stop"]


# --- _cmd_statusline: the chrome rendering (a parity fix: /heartbeat has
# only ever returned raw counts, never a pre-rendered line; found live, the day of the flip,
# that this was ENTIRELY missing and would have rendered a blank status bar) --------------

def _heartbeat_result(**overrides: Any) -> dict[str, Any]:
    base = {
        "briefs": 0, "mail": 0, "dm": 0, "flight": 0, "souls": 3, "wakes": 2,
        "owed": 0, "owed_here": 0, "sick": [], "spend": [0.0, 0.0, 0],
        "resolved_project": "osiris", "resolved_intent": "claude-sonnet-5",
        "resolved_seat_handle": "opsbot",
    }
    base.update(overrides)
    return base


def test_statusline_renders_the_full_line_on_a_clean_heartbeat(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        osiris_hook, "_post", lambda url, data, timeout=3: {"result": _heartbeat_result()})
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    rc = osiris_hook._cmd_statusline({
        "workspace": {"current_dir": "/repo"}, "model": {"id": "claude-sonnet-5"},
        "session_id": "abcd1234",
    })
    assert rc == 0
    assert len(out) >= 1
    assert "opsbot" in out[0] and "osiris" in out[0]
    assert "fleet" not in out[0] and "wakes" not in out[0]   # premises-scoped bar
    assert "\u2709\ufe0e 0" in out[0]
    assert "owe" not in out[0]          # absent at zero (operator 2026-09-06)


def test_statusline_route_failure_reports_the_probe_not_a_diagnosis(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """CONTRACT DELIBERATELY CHANGED, 2026-09-01. This test previously asserted
    `graph unreachable`, the exact string that once sent someone chasing osiris-pg while
    that container had been up 27 hours and the real cause was an osiris-mcp restart from
    a routine deploy. A failed POST is evidence about the PROBE and nothing else, so the
    render now says so. Kept as a test (not deleted) because the fallback path still must
    exist, exit 0, and never invent counts.

    Also now ISOLATES THE CACHE: the original read the real ~/.osiris/statusline-cache,
    so once the cache landed this test's outcome depended on whatever other agents had
    written, a test that passes or fails on the machine's state, not the code's."""
    monkeypatch.setattr(osiris_hook, "_statusline_cache_path",
                        lambda project: tmp_path / "empty" / f"{project}.json")
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: None)
    # the render makes real TCP connects to the local pg/mcp/console ports when the route
    # gives no answer; without this the test fails whenever one of them is down (every deploy
    # restarts the mcp server), so it depended on the machine and not on the code
    monkeypatch.setattr(osiris_hook, "_first_dead_unit", lambda **kwargs: None)
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    rc = osiris_hook._cmd_statusline({"workspace": {"current_dir": "/repo"}})
    assert rc == 0
    assert "no answer" in out[0]
    assert "unreachable" not in out[0]


def test_statusline_names_a_dead_unit_when_the_probe_finds_one(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """The other half of the contract, with no real sockets: when the connect probe does
    find a dead port the render names it."""
    monkeypatch.setattr(osiris_hook, "_statusline_cache_path",
                        lambda project: tmp_path / "empty" / f"{project}.json")
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: None)
    monkeypatch.setattr(osiris_hook, "_first_dead_unit", lambda **kwargs: "mcp:8790")
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    assert osiris_hook._cmd_statusline({"workspace": {"current_dir": "/repo"}}) == 0
    assert "mcp:8790 unreachable" in out[0]


def test_statusline_marks_owed_here_red_when_nonzero(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        osiris_hook, "_post",
        lambda url, data, timeout=3: {"result": _heartbeat_result(owed_mine=3, stale_mine=1)})
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    osiris_hook._cmd_statusline({"workspace": {"current_dir": "/repo"}})
    assert "owe 3" in out[0]
    assert osiris_hook._RED in out[0]


def test_statusline_shows_a_dm_doorbell_even_with_zero_plain_mail(monkeypatch: Any) -> None:
    """thread from the old script: `dm` must light the segment by itself: mail 0 + flight 0
    + 7 DMs waiting must never render as a dim 'mail 0'."""
    monkeypatch.setattr(
        osiris_hook, "_post",
        lambda url, data, timeout=3: {"result": _heartbeat_result(dm=7)})
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    osiris_hook._cmd_statusline({"workspace": {"current_dir": "/repo"}})
    assert "✉\ufe0e 7" in out[0]  # one cell: what is addressed to you, nothing global
    assert f"{osiris_hook._DIM}mail 0{osiris_hook._RESET}" not in out[0]


def test_statusline_model_matches_declared_intent_renders_green(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        osiris_hook, "_post", lambda url, data, timeout=3: {"result": _heartbeat_result(
            resolved_intent="claude-sonnet-5")})
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    osiris_hook._cmd_statusline({
        "workspace": {"current_dir": "/repo"}, "model": {"id": "claude-sonnet-5"}})
    assert len(out) == 2
    assert f"{osiris_hook._GREEN}sonnet-5{osiris_hook._RESET}" in out[1]


def test_statusline_model_mismatch_with_no_operator_swap_renders_red(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        osiris_hook, "_post", lambda url, data, timeout=3: {"result": _heartbeat_result(
            resolved_intent="claude-opus-5")})
    monkeypatch.setattr(osiris_hook, "_operator_swap", lambda t, s, m: False)
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    osiris_hook._cmd_statusline({
        "workspace": {"current_dir": "/repo"}, "model": {"id": "claude-sonnet-5"}})
    assert "⚠ sonnet-5 (declared: opus-5)" in out[1]
    assert osiris_hook._RED in out[1]


def test_statusline_model_mismatch_confirmed_as_operator_choice_renders_amber(
    monkeypatch: Any,
) -> None:
    monkeypatch.setattr(
        osiris_hook, "_post", lambda url, data, timeout=3: {"result": _heartbeat_result(
            resolved_intent="claude-opus-5")})
    monkeypatch.setattr(osiris_hook, "_operator_swap", lambda t, s, m: True)
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    osiris_hook._cmd_statusline({
        "workspace": {"current_dir": "/repo"}, "model": {"id": "claude-sonnet-5"}})
    assert "your /model" in out[1]
    assert osiris_hook._AMBER in out[1]


def test_statusline_no_declared_intent_is_silent_not_an_alarm(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        osiris_hook, "_post", lambda url, data, timeout=3: {"result": _heartbeat_result(
            resolved_intent=None)})
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    osiris_hook._cmd_statusline({
        "workspace": {"current_dir": "/repo"}, "model": {"id": "claude-sonnet-5"},
        "context_window": {"used_percentage": 40}})
    # only the ctx segment on the vitals line, no model warning at all
    assert len(out) == 2
    assert "sonnet-5" not in out[1]
    assert "⚠" not in out[1]


def test_statusline_ctx_pct_from_payload_colors_by_threshold(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        osiris_hook, "_post", lambda url, data, timeout=3: {"result": _heartbeat_result()})
    out = []
    monkeypatch.setattr("builtins.print", lambda s="": out.append(s))
    osiris_hook._cmd_statusline({
        "workspace": {"current_dir": "/repo"},
        "context_window": {"used_percentage": 90, "context_window_size": 200000}})
    assert f"{osiris_hook._RED}ctx 90%{osiris_hook._RESET}" in out[1]


def test_operator_swap_reads_the_transcript_command_record(tmp_path: Any) -> None:
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({
        "type": "user", "isSidechain": False,
        "message": {"content": "<command-name>/model</command-name>"},
    }) + "\n")
    assert osiris_hook._operator_swap(str(t), "swapop01", "claude-opus-5") is True


def test_operator_swap_false_with_no_command_in_transcript(tmp_path: Any) -> None:
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({"type": "assistant", "message": {"content": "ok"}}) + "\n")
    assert osiris_hook._operator_swap(str(t), "swapop02", "claude-opus-5") is False


# --- render_whisper: ported verbatim from osiris_whisper.py (a parity fix:
# /automount has only ever returned automount()'s own raw structured output, never a
# rendered "intro"/"message" string; found live, the same day as the flip). Same test
# suite tests/test_whisper.py already proved against the pre-port function. -------------

def _whisper_base(**extra: Any) -> dict[str, Any]:
    out = {"agent": "agent:abc12345", "project": "osiris", "model": "claude-sonnet-5",
           "resolved": True, "mail": 0, "mail_asks": 0, "desk": 0, "seat": None, "thin": False,
           "job_dir": "/home/asuramaya/.claude/jobs/abc12345"}
    out.update(extra)
    return out


def test_render_whisper_drops_the_top_of_wall_reprint() -> None:
    """Context-bloat diet: orient() already shows the
    wall, so the whisper no longer re-prints it, even when the payload carries
    obligations; the key is simply ignored."""
    out = _whisper_base(obligations=[
        {"id": "12a58447", "summary": "handoff note, first shift to second", "kind": "obligation"},
        {"id": "9dc3ce8b", "summary": "read-side adoption of the visit class"},
    ])
    text = osiris_hook.render_whisper(out, cwd="/home/asuramaya/.osiris/seats/office1", env_job="")
    assert "Top of your project's wall" not in text
    assert "[12a58447]" not in text


def test_render_whisper_mechanical_seat_mount_says_exactly_one_sentence(
) -> None:
    """THE MECHANICAL SEAT MOUNT short-circuit: a passive body dropped
    into a project tree gets told exactly one thing, never the normal glance -- even when
    the payload also carries mail/pulse/obligations, none of it prints."""
    out = _whisper_base(
        mechanical_seat_mount={"seat_id": "seat:x", "handle": "Chowder", "minted": True},
        mail=7, mail_asks=2, pulse="3 live", obligations=[{"id": "abc", "summary": "x"}])
    text = osiris_hook.render_whisper(out, cwd="/code/monsterhouse", env_job="")
    assert text == "◈ OSIRIS — you are Chowder, mounted in osiris, do nothing until spoken to."
    assert "mail" not in text.lower()
    assert "pulse" not in text.lower()


def test_render_whisper_hedges_an_unconfirmed_swap() -> None:
    out = _whisper_base(swap="claude-fable-5 → claude-haiku-4-5")
    text = osiris_hook.render_whisper(out, cwd="/x", env_job="")
    assert "Possible model seam" in text and "unconfirmed" in text


def test_render_whisper_speaks_plainly_on_a_witnessed_operator_swap() -> None:
    out = _whisper_base(swap="claude-fable-5 → claude-opus-4-8 [operator /model]")
    text = osiris_hook.render_whisper(out, cwd="/x", env_job="")
    assert "the OPERATOR's own deliberate choice" in text
    assert "Possible model seam" not in text


def test_render_whisper_succession_pointer_by_query() -> None:
    out = _whisper_base(minted="agent:ad1a1cb0-g40-xiii", succession={
        "thread_id": "12a58447", "thread_summary": "handoff note, first shift to second"})
    text = osiris_hook.render_whisper(out, cwd="/x", env_job="")
    assert "MINTED as this lineage's successor" in text
    assert "[12a58447] handoff note, first shift to second" in text


def test_render_whisper_succession_falls_back_with_no_query_result() -> None:
    out = _whisper_base(minted="agent:ad1a1cb0-g40-xiii")
    text = osiris_hook.render_whisper(out, cwd="/x", env_job="")
    assert "check your project's open threads for the succession note" in text


def test_render_whisper_identity_anchor_unconditional_no_mint_needed() -> None:
    out = _whisper_base(identity_anchor={
        "charter_file": "/home/asuramaya/.osiris/seats/office1/charter.md"})
    text = osiris_hook.render_whisper(out, cwd="/x", env_job="")
    assert "MINTED" not in text
    assert "your charter file is /home/asuramaya/.osiris/seats/office1/charter.md" in text


def test_render_whisper_names_a_missing_charter_loudly() -> None:
    """The same fact settle()'s terminal box checks, said at session start
    instead: must render with the ⚠ marker every other loud whisper line uses."""
    out = _whisper_base(charter_missing="UNDECLARED — call charter(repos=[...]) naming "
                                         "the repos you govern before writing anywhere")
    text = osiris_hook.render_whisper(out, cwd="/x", env_job="")
    assert "⚠ CHARTER: UNDECLARED — call charter(repos=[...])" in text


def test_render_whisper_omits_charter_line_when_chartered() -> None:
    text = osiris_hook.render_whisper(_whisper_base(), cwd="/x", env_job="")
    assert "CHARTER:" not in text


def test_render_whisper_already_mounted_when_env_matches_anchor() -> None:
    out = _whisper_base(job_dir="/home/asuramaya/.claude/jobs/abc12345")
    text = osiris_hook.render_whisper(
        out, cwd="/x", env_job="/home/asuramaya/.claude/jobs/abc12345")
    assert "ALREADY MOUNTED" in text


def test_render_whisper_mail_count_names_asks() -> None:
    out = _whisper_base(mail=3, mail_asks=1)
    text = osiris_hook.render_whisper(out, cwd="/x", env_job="")
    assert "3 unread fleet messages" in text
    # ported verbatim, pre-existing pluralization quirk and all (osiris_whisper.py's own
    # `'s' if asks == 1 else ''` is inverted from what "asks == 1" suggests): out of scope
    # for this parity fix to silently correct.
    assert "1 asks something of you" in text


def test_render_whisper_anonymous_offers_the_claim() -> None:
    text = osiris_hook.render_whisper(_whisper_base(seat=None), cwd="/x", env_job="")
    assert "You are ANONYMOUS" in text


def test_render_whisper_named_seat_names_the_dm_address() -> None:
    out = _whisper_base(seat="OpsTag XXXVIII")
    text = osiris_hook.render_whisper(out, cwd="/x", env_job="")
    assert "You answer to the name OpsTag XXXVIII" in text
    assert "send(to_agent='OpsTag')" in text


def test_render_whisper_collapses_to_one_orient_pointer_naming_get_status_first() -> None:
    """Context-bloat diet: the whisper used to point
    at orient() up to 6 separate times across its own optional bits; now exactly one
    remains, in the closing ritual line, and it names get_status(), the cheap check, before
    orient(), the deep one, so a fresh session doesn't default to the 59K-char briefing."""
    out = _whisper_base(minted="agent:ad1a1cb0-g40-xiii", away={"threads": ["t1"]})
    text = osiris_hook.render_whisper(out, cwd="/x", env_job="")
    assert text.count("orient()") == 1
    assert "get_status() for a quick check, orient() for the deep briefing" in text


def test_render_whisper_drops_the_durable_anchor_mechanics_paragraph() -> None:
    """Same diet: the mount-again mechanics paragraph moves to orient()'s own output,
    read on demand rather than pushed on every boot."""
    out = _whisper_base(job_dir="/home/asuramaya/.claude/jobs/abc12345")
    text = osiris_hook.render_whisper(
        out, cwd="/x", env_job="/home/asuramaya/.claude/jobs/abc12345")
    assert "YOUR DURABLE ANCHOR" not in text


# --- _cmd_whisper: the request body must carry the env-derived attach/bridge/spawn fields
# the harness's own stdin JSON never provides (found live, the same day as the flip: a
# structural continuity gap, not merely a missing banner) ------------------------------

def test_cmd_whisper_carries_the_attach_env_vars(monkeypatch: Any) -> None:
    monkeypatch.setenv("OSIRIS_SEAT_ID", "seat:abc123")
    monkeypatch.setenv("OSIRIS_ATTACH_TOKEN", "tok-xyz")
    monkeypatch.setenv("OSIRIS_SPAWNED_BY", "agent:parent001")
    monkeypatch.setenv("OSIRIS_SPAWN_TYPE", "subagent")
    monkeypatch.setenv("CLAUDE_CODE_BRIDGE_SESSION_ID", "bridge-001")
    captured: dict[str, Any] = {}

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any]:
        captured.update(data)
        return {"agent": "agent:x", "seat": None, "mail": 0}

    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: None)
    osiris_hook._cmd_whisper({"session_id": "s1", "cwd": "/repo"})
    assert captured["seat_id"] == "seat:abc123"
    assert captured["attach_token"] == "tok-xyz"
    assert captured["spawned_by"] == "agent:parent001"
    assert captured["spawn_type"] == "subagent"
    assert captured["bridge_session_id"] == "bridge-001"


def test_cmd_whisper_no_session_id_or_cwd_is_a_clean_noop(monkeypatch: Any) -> None:
    def _unreachable(*a: Any, **k: Any) -> None:
        raise AssertionError("must never POST with no session_id/cwd")

    monkeypatch.setattr(osiris_hook, "_post", _unreachable)
    assert osiris_hook._cmd_whisper({}) == 0


# --- bg-spare bodies never mint or mount (found live: pid 2979241, cmdline
# `claude bg-spare --bg-spare .../claim.sock`, cwd the bare container root, zero turns
# ever, its own heartbeat refreshing agent_mounts every few minutes; the phantom-fold
# correctly retired the resulting false_mint generation, but the mount row itself kept
# refreshing, so deploy's false-mint-live gate refused forever) ------------------------

def test_is_bg_spare_process_reads_the_parent_cmdline(monkeypatch: Any) -> None:
    monkeypatch.setattr(osiris_hook.os, "getppid", lambda: 9999)

    def _fake_read_bytes(self: Path) -> bytes:
        assert str(self) == "/proc/9999/cmdline"
        return b"claude\x00bg-spare\x00--bg-spare\x00/tmp/x/y.claim.sock\x00"

    monkeypatch.setattr(Path, "read_bytes", _fake_read_bytes)
    assert osiris_hook._is_bg_spare_process() is True


def test_is_bg_spare_process_false_for_an_ordinary_session(monkeypatch: Any) -> None:
    monkeypatch.setattr(osiris_hook.os, "getppid",
                        lambda: osiris_hook.os.getpid())  # this test process itself
    assert osiris_hook._is_bg_spare_process() is False


def test_is_bg_spare_process_fails_open_when_proc_is_unreadable(monkeypatch: Any) -> None:
    monkeypatch.setattr(osiris_hook.os, "getppid", lambda: -1)  # never a real pid
    assert osiris_hook._is_bg_spare_process() is False


def test_cmd_whisper_never_mints_a_bg_spare_body(monkeypatch: Any) -> None:
    def _unreachable(*a: Any, **k: Any) -> None:
        raise AssertionError("a bg-spare has no identity until claimed: must never POST")

    monkeypatch.setattr(osiris_hook, "_is_bg_spare_process", lambda: True)
    monkeypatch.setattr(osiris_hook, "_post", _unreachable)
    assert osiris_hook._cmd_whisper({"session_id": "spare-s1", "cwd": "/home/user/code"}) == 0


def test_cmd_whisper_still_mints_an_ordinary_session(monkeypatch: Any) -> None:
    captured: dict[str, Any] = {}

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any]:
        captured.update(data)
        return {"agent": "agent:x", "seat": None, "mail": 0}

    monkeypatch.setattr(osiris_hook, "_is_bg_spare_process", lambda: False)
    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: None)
    osiris_hook._cmd_whisper({"session_id": "s1", "cwd": "/repo"})
    assert captured["session_id"] == "s1"


def test_cmd_whisper_prints_the_rendered_banner(monkeypatch: Any) -> None:
    monkeypatch.setattr(
        osiris_hook, "_post",
        lambda url, data, timeout=3: {"agent": "agent:x", "seat": None, "mail": 0,
                                      "job_dir": "/j/x"})
    out = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: (None if kw else out.append(s)))
    rc = osiris_hook._cmd_whisper({"session_id": "s1", "cwd": "/repo"})
    assert rc == 0
    assert len(out) == 1
    assert "◈ OSIRIS" in out[0]


def test_cmd_whisper_route_unreachable_prints_the_manual_hint(monkeypatch: Any) -> None:
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: None)
    out = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: (None if kw else out.append(s)))
    osiris_hook._cmd_whisper({"session_id": "s1", "cwd": "/repo"})
    assert "unreachable" in out[0]
    assert "mount(cwd='/repo')" in out[0]


def test_cmd_whisper_logs_the_connected_diagnostic_to_stderr(monkeypatch: Any, capsys: Any) -> None:
    monkeypatch.setattr(
        osiris_hook, "_post",
        lambda url, data, timeout=3: {"agent": "agent:x", "seat": None, "mail": 0,
                                      "job_dir": "/j/x"})
    osiris_hook._cmd_whisper({"session_id": "s1", "cwd": "/repo"})
    assert "connected" in capsys.readouterr().err


# --- session-end/precompact/spawn: stderr diagnostic parity ----------------
# The retirement's own parity proof (run both paths against a real capture server, diff the
# wire output, never a read-and-conclude claim) found the request bodies matched byte-for-
# byte, but the retired scripts always logged "posted {url}: connected/failed" to stderr on
# every attempt and the ported versions were silent, with no replacement, unlike whisper's own
# user-visible fallback message on failure. Restored via the shared `_log_post` helper.

def test_session_end_logs_the_connected_diagnostic(monkeypatch: Any) -> None:
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: {"ok": True})
    out = []
    monkeypatch.setattr("sys.stderr", type("F", (), {"write": lambda self, s: out.append(s),
                                                       "flush": lambda self: None})())
    osiris_hook._cmd_session_end({"session_id": "sid-x"})
    assert "connected" in "".join(out)


def test_session_end_logs_the_failed_diagnostic(monkeypatch: Any) -> None:
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: None)
    out = []
    monkeypatch.setattr("sys.stderr", type("F", (), {"write": lambda self, s: out.append(s),
                                                       "flush": lambda self: None})())
    osiris_hook._cmd_session_end({"session_id": "sid-x"})
    assert "failed" in "".join(out)


def test_precompact_logs_the_diagnostic_only_for_absolute_transcripts(monkeypatch: Any) -> None:
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: {"ok": True})
    out = []
    monkeypatch.setattr("sys.stderr", type("F", (), {"write": lambda self, s: out.append(s),
                                                       "flush": lambda self: None})())
    osiris_hook._cmd_precompact({"transcript_path": "relative.jsonl"})
    assert not out
    osiris_hook._cmd_precompact({"transcript_path": "/abs/path.jsonl"})
    assert "connected" in "".join(out)


def test_spawn_logs_the_diagnostic_only_with_an_agent_id(monkeypatch: Any) -> None:
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: {"ok": True})
    out = []
    monkeypatch.setattr("sys.stderr", type("F", (), {"write": lambda self, s: out.append(s),
                                                       "flush": lambda self: None})())
    osiris_hook._cmd_spawn({"session_id": "s", "agent_id": ""})
    assert not out
    osiris_hook._cmd_spawn({"session_id": "s", "agent_id": "agent-x"})
    assert "connected" in "".join(out)


def _fake_stdout_print(out: list[str]) -> Any:
    """Captures only STDOUT prints (the hookSpecificOutput JSON); _log_post's own
    diagnostic always targets file=sys.stderr and must not be conflated with it."""
    def _p(s: str = "", **kw: Any) -> None:
        if kw.get("file") is None:
            out.append(s)
    return _p


def test_spawn_start_prints_the_fork_orientation_as_additional_context(
    monkeypatch: Any,
) -> None:
    """SubagentStart is NOT in Claude Code's
    plain-stdout-as-context exception list, so a fork only ever sees this if it's shaped as
    hookSpecificOutput.additionalContext JSON: the one place this client emits that shape."""
    monkeypatch.setattr(
        osiris_hook, "_post",
        lambda url, data, timeout=3: {"spawn": "agent:forkabcd", "of": "agent:parent",
                                      "fork_orientation": "you are a FORK, worker 15"})
    out: list[str] = []
    monkeypatch.setattr("builtins.print", _fake_stdout_print(out))
    rc = osiris_hook._cmd_spawn({"session_id": "s", "agent_id": "agent-forkabcd",
                                 "agent_type": "fork", "hook_event_name": "SubagentStart"})
    assert rc == 0
    payload = json.loads(out[0])
    assert payload["hookSpecificOutput"]["hookEventName"] == "SubagentStart"
    assert "you are a FORK" in payload["hookSpecificOutput"]["additionalContext"]


def test_spawn_stop_never_prints_orientation(monkeypatch: Any) -> None:
    """Stop has nothing left to orient: even if the server echoed a fork_orientation, the
    Stop phase must never print it (it would be a stray, unexplained stdout line)."""
    monkeypatch.setattr(
        osiris_hook, "_post",
        lambda url, data, timeout=3: {"spawn": "agent:forkabcd", "of": "agent:parent",
                                      "fork_orientation": "you are a FORK"})
    out: list[str] = []
    monkeypatch.setattr("builtins.print", _fake_stdout_print(out))
    rc = osiris_hook._cmd_spawn({"session_id": "s", "agent_id": "agent-forkabcd",
                                 "agent_type": "fork", "hook_event_name": "SubagentStop"})
    assert rc == 0
    assert out == []


def test_spawn_start_with_no_orientation_prints_nothing(monkeypatch: Any) -> None:
    """An ordinary (non-fork) subagent's start carries no fork_orientation: silent, as
    before this fix."""
    monkeypatch.setattr(
        osiris_hook, "_post",
        lambda url, data, timeout=3: {"spawn": "agent:plainxyz", "of": "agent:parent"})
    out: list[str] = []
    monkeypatch.setattr("builtins.print", _fake_stdout_print(out))
    rc = osiris_hook._cmd_spawn({"session_id": "s", "agent_id": "agent-plainxyz",
                                 "agent_type": "general-purpose",
                                 "hook_event_name": "SubagentStart"})
    assert rc == 0
    assert out == []


# --- anchor: the channel parity audit --------------------------------------
# The stub that shipped at the hook migration only stamped a raw session_id onto EVERY
# osiris call, ungated, and echoed the whole hook payload back in the WRONG envelope (no
# hookSpecificOutput wrapper), meaning even that stamp would never have reached a real
# tool call. Ported verbatim from osiris_mount_anchor.py: job_dir derivation, ANCHOR_AWARE/
# SPAWN_AWARE gating, the MAIN-session strip, and the CLAUDE_CODE_BRIDGE_SESSION_ID env read,
# a read the stub dropped entirely, the same class of gap already found
# in whisper and statusline.

def test_anchor_the_hook_and_the_SERVER_stay_in_lockstep() -> None:
    import inspect

    import src.mcp_server as srv
    from scripts.osiris_hook import _ANCHOR_AWARE

    for name in sorted(_ANCHOR_AWARE):
        fn = getattr(srv, name.removeprefix("mcp__osiris__"), None)
        assert fn is not None, f"{name} is stamped by the hook but does not exist on the server"
        assert "session_anchor" in inspect.signature(fn).parameters, (
            f"{name} is in _ANCHOR_AWARE but its signature does not accept `session_anchor`")


def test_anchor_SPAWN_AWARE_stays_in_lockstep_with_the_server() -> None:
    import inspect

    import src.mcp_server as srv
    from scripts.osiris_hook import _SPAWN_AWARE

    for name in sorted(_SPAWN_AWARE):
        fn = getattr(srv, name.removeprefix("mcp__osiris__"), None)
        assert fn is not None, f"{name} is stamped by the hook but does not exist on the server"
        assert "subagent_id" in inspect.signature(fn).parameters, (
            f"{name} is in _SPAWN_AWARE but its signature does not accept `subagent_id`")


# Tools that accept a spawn stamp but must never receive one from the hook: each changes
# something no sub-agent should do in its own name (settings, backups, machine identity,
# resuming another session).
_SPAWN_DELIBERATELY_UNSTAMPED = {
    "backup_settings": "a spawn never changes the backup configuration",
    "declare_machine_identity": "a spawn never declares what machine this is",
    "resume": "a spawn never resumes another session",
    "settings": "a spawn never writes the settings registry",
}


async def test_anchor_every_tool_that_takes_a_spawn_stamp_is_stamped_by_the_hook() -> None:
    """The other half of the lockstep: the test above proves every stamped name exists and
    accepts the field; this proves no tool that accepts it is left out. The closed list went
    stale when several tools were consolidated: a spawn writing through the new names was
    attributed to its parent, and asking who it was returned the parent's name."""
    import src.mcp_server as srv
    from scripts.osiris_hook import _SPAWN_AWARE

    listed = await srv.mcp.list_tools()
    stampable = set()
    for tool in listed:
        schema = tool.inputSchema
        branches = schema.get("anyOf") or schema.get("oneOf") or []
        takes = "subagent_id" in schema.get("properties", {}) or (
            bool(branches) and all("subagent_id" in b.get("properties", {}) for b in branches))
        if takes:
            stampable.add(tool.name)
    stamped = {n.removeprefix("mcp__osiris__") for n in _SPAWN_AWARE}
    missing = sorted(stampable - stamped - set(_SPAWN_DELIBERATELY_UNSTAMPED))
    assert not missing, (
        f"tools that take `subagent_id` but are not in the hook's _SPAWN_AWARE: {missing}. "
        "Add each, or list it in _SPAWN_DELIBERATELY_UNSTAMPED with the reason.")
    assert set(_SPAWN_DELIBERATELY_UNSTAMPED) <= stampable, "an exclusion names a tool that no "\
        "longer takes the stamp: remove it from _SPAWN_DELIBERATELY_UNSTAMPED"


def test_anchor_a_spawn_is_stamped_on_the_consolidated_write_tools_and_get_status() -> None:
    for tool in ("thread", "practice", "lease", "record_artifact", "record_evaluation",
                 "get_status"):
        out = _run_anchor({"tool_name": f"mcp__osiris__{tool}",
                           "session_id": "513aa520-6f1e-4807-948d-2e0820af1574",
                           "agent_id": "agent-abc", "agent_type": "worker",
                           "tool_input": {}})
        ti = out["hookSpecificOutput"]["updatedInput"]  # type: ignore[index]
        assert ti["subagent_id"] == "agent-abc", f"{tool} was not stamped for a spawn"


def test_anchor_rides_every_call_not_only_mount() -> None:
    for tool in ("inbox", "send", "orient", "record_decision", "open_thread", "resolve_thread"):
        out = _run_anchor({"tool_name": f"mcp__osiris__{tool}",
                           "session_id": "513aa520-6f1e-4807-948d-2e0820af1574",
                           "tool_input": {}})
        anchor = out["hookSpecificOutput"]["updatedInput"]["session_anchor"]  # type: ignore[index]
        assert str(anchor).endswith("/jobs/513aa520"), f"{tool} rode without its anchor"


def test_anchor_a_spawn_never_gets_a_seat_anchor() -> None:
    out = _run_anchor({"tool_name": "mcp__osiris__open_thread",
                       "session_id": "513aa520-6f1e-4807-948d-2e0820af1574",
                       "agent_id": "agent-abc", "agent_type": "Explore",
                       "tool_input": {}})
    ti = out["hookSpecificOutput"]["updatedInput"]  # type: ignore[index]
    assert "session_anchor" not in ti
    assert ti["subagent_id"] == "agent-abc"  # type: ignore[index]


def test_anchor_main_session_strips_a_stale_spawn_stamp() -> None:
    out = _run_anchor({"tool_name": "mcp__osiris__open_thread",
                       "session_id": "513aa520-6f1e-4807-948d-2e0820af1574",
                       "tool_input": {"subagent_id": "agent-stale"}})
    ti = out["hookSpecificOutput"]["updatedInput"]  # type: ignore[index]
    assert "subagent_id" not in ti


def test_anchor_an_agents_own_anchor_is_never_overwritten() -> None:
    out = _run_anchor({"tool_name": "mcp__osiris__orient",
                       "session_id": "513aa520-6f1e-4807-948d-2e0820af1574",
                       "tool_input": {"session_anchor": "/home/x/.claude/jobs/deadbeef"}})
    if out:
        ti = out["hookSpecificOutput"]["updatedInput"]  # type: ignore[index]
        assert ti["session_anchor"] == "/home/x/.claude/jobs/deadbeef"  # type: ignore[index]


def test_anchor_mount_gets_transcript_path_and_bridge_id_stamped(monkeypatch: Any) -> None:
    import os as _os

    env = dict(_os.environ)
    env["CLAUDE_CODE_BRIDGE_SESSION_ID"] = "bridge-xyz"
    out = _run_anchor({"tool_name": "mcp__osiris__mount",
                       "session_id": "513aa520-6f1e-4807-948d-2e0820af1574",
                       "transcript_path": "/home/x/.claude/projects/p/other-sid.jsonl",
                       "tool_input": {}}, env=env)
    ti = out["hookSpecificOutput"]["updatedInput"]  # type: ignore[index]
    assert ti["transcript_path"] == "/home/x/.claude/projects/p/other-sid.jsonl"
    assert ti["bridge_session_id"] == "bridge-xyz"


def test_anchor_a_non_osiris_tool_is_never_touched() -> None:
    assert _run_anchor({"tool_name": "Bash", "session_id": "513aa520-aaaa",
                        "tool_input": {"command": "ls"}}) == {}


def test_anchor_output_uses_the_hookSpecificOutput_envelope_only_when_changed() -> None:
    """The stub this fix replaces echoed the WHOLE hook payload unconditionally, in a shape
    the harness's PreToolUse contract does not recognize: no `hookSpecificOutput.updatedInput`
    means the harness never applies the edit at all, silently. Unchanged input must print
    NOTHING (the harness leaves the call alone), never a no-op envelope."""
    import os as _os

    env = dict(_os.environ)
    env.pop("CLAUDE_CODE_BRIDGE_SESSION_ID", None)  # this session's own env must not leak in
    out = subprocess.run([sys.executable, str(_HOOK_SCRIPT), "anchor"],
                         input=json.dumps({"tool_name": "mcp__osiris__mount",
                                          "session_id": "",
                                          "tool_input": {}}),
                         capture_output=True, text=True, check=False, env=env)
    assert out.stdout.strip() == ""


# ---------------------------------------------------------------------------
# THE STATUSLINE MUST SELF-HEAL ACROSS A RESTART: everything needs to keep working across
# a restart without manual intervention. It made ONE POST on a 1-second budget with
# no retry and no cache, so any miss (every `osiris deploy` restarts osiris-mcp) painted
# the bar `graph unreachable`, naming a subsystem that was up the whole time. These prove
# the three states stay APART: LIVE, STALE (cached, marked), SILENT (nothing known).
# ---------------------------------------------------------------------------

_COUNTS = {"briefs": 3, "mail": 1, "dm": 0, "flight": 0, "souls": 7, "wakes": 4, "team": 7,
           "team_of": 8, "owed_here": 2, "owed_mine": 2, "stale_mine": 0, "sick": [],
           "spend": [0.0, 0.0, 0],
           "resolved_project": "osiris"}


def _statusline(
    monkeypatch: Any, tmp_path: Path, *, answer: Any, project_hint: str | None = "testproj",
    session_id: str | None = None, dead_unit: str | None = None,
) -> str:
    """Render one statusline with `_post` stubbed and the cache redirected into tmp.

    `project_hint` stands in for the hook's `_pin_value(cwd, 'project')` filesystem pin-climb,
    defaulted to a resolvable name so these tests exercise the cache's ordinary, keyed
    behavior; pass `None` to exercise the unresolved-project path instead (no `.osiris`
    pin anywhere up the tree, e.g. a bare seat-office container or an unpinned repo).

    `dead_unit` stubs `_first_dead_unit`, defaults to None (every
    port answers), the same "no diagnosis available" shape every existing no-answer test
    here already expects; pass e.g. "mcp:8790" to exercise the naming path instead of
    letting these tests reach real sockets on the box."""
    monkeypatch.setattr(osiris_hook, "_statusline_cache_path",
                        lambda project: tmp_path / f"{project}.json")
    monkeypatch.setattr(osiris_hook, "_post",
                        lambda *a, **k: answer() if callable(answer) else answer)
    monkeypatch.setattr(osiris_hook, "_first_dead_unit", lambda **_kw: dead_unit)
    monkeypatch.setattr(osiris_hook, "_pin_value",
                        lambda cwd, key: project_hint if key == "project" else None)
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        osiris_hook._cmd_statusline({"workspace": {"current_dir": "/tmp/x"},
                                     "model": {"id": "claude-opus-5"},
                                     **({"session_id": session_id} if session_id else {})})
    return buf.getvalue()


def test_statusline_live_answer_renders_counts_and_no_stale_marker(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    out = _statusline(monkeypatch, tmp_path, answer={"result": _COUNTS})
    assert "team 7/8" in out and "owe 2" in out
    assert "ago" not in out                # a live answer is never marked stale
    assert "graph" not in out              # and never carries a failure word


def test_statusline_falls_back_to_cache_and_marks_it_rather_than_crying_unreachable(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """THE ACTUAL FAILURE SEEN LIVE. A miss must render the last good counts with a
    marker, never `graph unreachable`, which blamed Postgres while it was up 27 hours."""
    _statusline(monkeypatch, tmp_path, answer={"result": _COUNTS})   # warm the cache
    out = _statusline(monkeypatch, tmp_path, answer=None)            # now the probe misses
    assert "team 7/8" in out and "owe 2" in out    # last-known-good survives the miss
    assert "ago" in out                           # ...and is HONESTLY marked as cached
    assert "unreachable" not in out


def test_statusline_marks_a_zero_second_old_cache_as_stale_too(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """Gating the marker on the AGE (`if stale_age`) instead of on the SOURCE made a
    cache written under a second ago render IDENTICALLY to a live answer, collapsing the
    two states in the very line meant to keep them apart. Caught in live testing, not review."""
    _statusline(monkeypatch, tmp_path, answer={"result": _COUNTS})
    out = _statusline(monkeypatch, tmp_path, answer=None)
    assert "0s ago" in out   # age really is 0 here; the marker must still appear


def test_statusline_never_caches_the_callers_own_identity(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """The cache file is SHARED by every agent on the project. Caching caller-scoped fields
    let one seat's bar wear another's name (seen live: a probe from the osiris tree rendered
    a different worker's handle off a cached row). Counts are the project's; identity is not."""
    _statusline(monkeypatch, tmp_path,
                answer={"result": {**_COUNTS, "resolved_seat_handle": "workerbot",
                                   "resolved_intent": "claude-opus-5"}})
    # Find the file by GLOB, not by guessing its name: the cache key comes from
    # read_project_label(cwd), a real filesystem pin-climb, so hard-coding "osiris.json"
    # asserted a resolution this test never controls.
    written = list(tmp_path.glob("*.json"))
    assert len(written) == 1, f"expected exactly one cache file, got {written}"
    cached = json.loads(written[0].read_text())["payload"]
    assert "resolved_seat_handle" not in cached
    assert "resolved_intent" not in cached
    assert cached["souls"] == 7          # the shared counts DO survive


def test_statusline_renders_the_project_owned_suffix_beside_owe(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """Per a measured live report: the bar's own `owe N` gains a
    `(+M project)` suffix for obligations project-owned in a project you govern."""
    out = _statusline(monkeypatch, tmp_path,
                       answer={"result": {**_COUNTS, "owed_mine_project": 11}})
    assert "owe 2 (+11 project)" in out


def test_statusline_shows_the_project_suffix_even_with_zero_personal_owe(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """The whole point: a seat with zero PERSONAL debt can still be sitting on real
    project pressure no individual `owe` count would ever surface: the cell must not
    stay hidden just because owed_mine/stale_mine are both 0."""
    out = _statusline(monkeypatch, tmp_path,
                       answer={"result": {**_COUNTS, "owed_mine": 0, "stale_mine": 0,
                                          "owed_mine_project": 5}})
    assert "owe 0 (+5 project)" in out


def test_statusline_omits_the_project_suffix_when_zero(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    out = _statusline(monkeypatch, tmp_path, answer={"result": _COUNTS})
    assert "project)" not in out


def test_statusline_puts_the_sick_warning_at_the_far_right_of_the_line(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """The warning belongs at the right end of the chrome so the standard lines are not
    displaced. Before this, sick_s/spend_s sat right after
    the project cell, so a sick sense shoved owe/mail/team rightward every time one
    fired. Order now: project, owe, mail, team, the stale marker, THEN the alarms."""
    out = _statusline(monkeypatch, tmp_path,
                       answer={"result": {**_COUNTS, "sick": ["etherscan"]}})
    line1 = out.splitlines()[0]
    project_i = line1.index("osiris")
    mail_i = line1.index("✉")
    team_i = line1.index("team 7/8")
    warning_i = line1.index("not sensing")
    assert project_i < mail_i < team_i < warning_i


def test_statusline_with_no_answer_and_no_cache_says_only_what_it_knows(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """SILENT: never invent zeroed counts (a confident `owe 0` is worse than silence), and
    never name a subsystem this probe cannot see. It knows one thing: it got no answer."""
    out = _statusline(monkeypatch, tmp_path, answer=None)
    assert "no answer" in out
    assert "unreachable" not in out
    assert "owe 0" not in out            # absence of data is NOT a count of zero


def test_statusline_no_answer_names_the_first_dead_unit(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """Reboot survival, the fleet half: a pg-reachable-but-mcp-dead
    case used to render the identical bare "no answer" as every-unit-dead: this names
    which one, so the reader does not have to guess."""
    out = _statusline(monkeypatch, tmp_path, answer=None, dead_unit="mcp:8790")
    assert "no answer" in out
    assert "mcp:8790" in out
    assert "unreachable" in out


def test_first_dead_unit_probes_pg_before_mcp_before_console(
    monkeypatch: Any,
) -> None:
    """Dependency order matters: pg is named even when mcp would also fail to connect,
    since nothing downstream can be trusted once pg itself is unreachable."""
    import socket as socket_mod

    def _fake_create_connection(addr: tuple[str, int], timeout: float) -> Any:
        _host, port = addr
        if port == 5601:
            raise OSError("connection refused")
        import contextlib
        return contextlib.nullcontext()

    monkeypatch.setattr(socket_mod, "create_connection", _fake_create_connection)
    assert osiris_hook._first_dead_unit() == "pg:5601"


def test_first_dead_unit_returns_none_when_every_port_answers(
    monkeypatch: Any,
) -> None:
    import contextlib
    import socket as socket_mod

    monkeypatch.setattr(
        socket_mod, "create_connection",
        lambda addr, timeout: contextlib.nullcontext())
    assert osiris_hook._first_dead_unit() is None


def test_statusline_never_shares_the_ignorance_bucket_across_sessions(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """A LIVE SPECIMEN found in the field: two DIFFERENT sessions whose cwd carries no
    resolvable `.osiris` pin (a bare seat-office container; an unpinned side-project repo) both
    got `project_hint is None`, both fell into `cache_key = project_hint or "_"`, the SAME
    file, and one session's counts (not just its label) leaked into the other's bar on the
    next fallback read. `"_"` is not a project; it is "we could not tell," and a bucket keyed
    on ignorance has no shared identity to hold. Fix: never write, and never read, that bucket."""
    # Session A: unresolved project, live answer: must NOT write any cache file at all.
    out_a = _statusline(monkeypatch, tmp_path, answer={"result": _COUNTS}, project_hint=None)
    assert "team 7" in out_a
    assert list(tmp_path.glob("*.json")) == []

    # Session B: also unresolved, but its own probe MISSES: it must render SILENT, never
    # borrow session A's counts (there is nothing to borrow: A wrote nothing above, but the
    # rule holds even if some other unresolved caller had: the bucket is never read either).
    out_b = _statusline(monkeypatch, tmp_path, answer=None, project_hint=None)
    assert "no answer" in out_b
    assert "team 7" not in out_b
    assert "ago" not in out_b


def test_statusline_unpinned_cwd_with_a_session_heals_from_its_own_cache(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """THE SEAT-OFFICE-ROOT TAB: cwd is the seats container, whose pin
    is deliberately `kind = "container"` and never a project, so `project_hint` is None.
    With no cache key at all, every deploy restart rendered `? graph: no answer` for the
    whole restart window. A session-scoped key is safe (one writer, one reader) and carries
    the caller's OWN resolved identity, so the fallback bar wears its own name, not `?`."""
    live = {**_COUNTS, "resolved_seat_handle": "workerbot", "resolved_intent": "claude-opus-5"}
    out_a = _statusline(monkeypatch, tmp_path, answer={"result": live},
                        project_hint=None, session_id="sess-A")
    assert "workerbot\u00b7osiris" in out_a
    assert [p.name for p in tmp_path.glob("*.json")] == ["session-sess-A.json"]

    # The same session's probe misses across a restart: its own last answer, marked.
    out_a2 = _statusline(monkeypatch, tmp_path, answer=None,
                         project_hint=None, session_id="sess-A")
    assert "workerbot\u00b7osiris" in out_a2 and "team 7" in out_a2 and "ago" in out_a2
    assert "?" not in out_a2 and "no answer" not in out_a2

    # A DIFFERENT unpinned session never borrows it: its own miss stays silent.
    out_b = _statusline(monkeypatch, tmp_path, answer=None,
                        project_hint=None, session_id="sess-B")
    assert "no answer" in out_b and "team 7" not in out_b and "workerbot" not in out_b


def test_statusline_resolved_project_still_caches_normally(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """The fix is scoped to the unresolved/`None` case only: a real project keeps its
    ordinary shared, keyed cache (this is what every other project-scoped test here relies
    on continuing to work)."""
    _statusline(monkeypatch, tmp_path, answer={"result": _COUNTS}, project_hint="realproj")
    written = list(tmp_path.glob("*.json"))
    assert len(written) == 1
    assert written[0].name == "realproj.json"


def test_statusline_retries_once_before_giving_up(monkeypatch: Any, tmp_path: Path) -> None:
    """A restarting server is back within seconds; the retry is what makes a deploy
    invisible to the operator instead of a red bar on every live agent."""
    calls: list[int] = []

    def _flaky() -> Any:
        calls.append(1)
        return {"result": _COUNTS} if len(calls) > 1 else None

    out = _statusline(monkeypatch, tmp_path, answer=_flaky)
    assert len(calls) == 2               # first missed, second landed
    assert "team 7" in out and "ago" not in out   # and it counts as LIVE, not stale


def _settle_lines(at: str = "2026-12-24T10:00:00.000Z", *, complete: bool = True,
                  call: str = "t1") -> str:
    """What a conversation holds of one settle: the call and its answer."""
    return "".join(json.dumps(e) + "\n" for e in (
        {"type": "assistant", "timestamp": at, "message": {"content": [
            {"type": "tool_use", "id": call, "name": "mcp__osiris__settle", "input": {}}]}},
        {"type": "user", "timestamp": at, "message": {"content": [
            {"type": "tool_result", "tool_use_id": call,
             "content": json.dumps({"complete": complete, "boxes": {}})}]}}))


def test_cmd_stop_self_compacts_once_when_every_box_is_complete(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """Settle first, then the seam. With every offload box complete at or
    past SELF_COMPACT_PCT the hook asks the self_compact phase exactly once (marker file),
    never blocks the stop, and never asks while a box is missing (that path blocks with the
    offload ritual instead: the existing test above)."""
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({
        "type": "assistant",
        "message": {"model": "claude-sonnet-5", "usage": {"input_tokens": 180000}},
    }) + "\n" + _settle_lines())
    phases: list[str] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        phases.append(data["phase"])
        if data["phase"] == "deliverable":
            return {"result": {"n": 0, "senders": [], "window": 200000, "bands": {}}}
        if data["phase"] == "offload":
            return {"result": {}}  # nothing missing: settle already complete
        if data["phase"] == "self_compact":
            assert data["pct"] >= 70
            return {"result": {"compacted": True, "job_short": "selfcomp"}}
        return None

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    out: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    hook = {"session_id": "selfcomp-0000-4000-8000-000000000000", "cwd": "/x",
            "transcript_path": str(t)}
    assert osiris_hook._cmd_stop(hook) == 0
    assert not out                                       # the stop is never blocked
    assert phases.count("self_compact") == 1
    assert (tmp_path / "home" / ".claude" / "jobs" / "selfcomp"
            / ".osiris_self_compacted").exists()
    assert osiris_hook._cmd_stop(hook) == 0               # a second stop: marker holds
    assert phases.count("self_compact") == 1


def test_cmd_stop_self_compacts_even_after_the_soft_nudge_already_fired(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """THE FIRST LIVE ACCEPTANCE RUN: the soft nudge fired,
    the body settled to complete:true, ended its turn, and the hook returned at "soft
    already fired, below hard line" without re-checking the boxes, so the seam never came.
    A settled body past the line self-compacts regardless of which nudges already fired."""
    t = tmp_path / "t.jsonl"
    t.write_text(json.dumps({
        "type": "assistant",
        "message": {"model": "claude-sonnet-5", "usage": {"input_tokens": 184000}},
    }) + "\n" + _settle_lines())
    phases: list[str] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        phases.append(data["phase"])
        if data["phase"] == "deliverable":
            return {"result": {"n": 0, "senders": [], "window": 200000, "bands": {}}}
        if data["phase"] == "offload":
            return {"result": {}}  # settled: nothing missing
        if data["phase"] == "self_compact":
            return {"result": {"compacted": True}}
        return None

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    out: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    jobs = tmp_path / "home" / ".claude" / "jobs" / "softfire"
    jobs.mkdir(parents=True)
    (jobs / ".osiris_offload_blocked").touch()          # the soft nudge already fired
    hook = {"session_id": "softfire-0000-4000-8000-000000000000", "cwd": "/x",
            "transcript_path": str(t)}
    assert osiris_hook._cmd_stop(hook) == 0
    assert not out
    assert phases.count("self_compact") == 1
    assert (jobs / ".osiris_self_compacted").exists()


def test_statusline_envelope_counts_needs_not_every_unread_broadcast(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """Seen live: every worker showed "9", nine fyi deploy broadcasts nobody had
    acked. The envelope renders the heartbeat's `needs` (direct mail + non-fyi room mail),
    never the raw unread count."""
    out = _statusline(monkeypatch, tmp_path,
                      answer={"result": {**_COUNTS, "mail": 9, "dm": 0, "needs": 1}})
    assert "\u2709\ufe0e 1" in out and "\u2709\ufe0e 9" not in out


def test_statusline_owe_is_yours_and_briefs_is_gone(monkeypatch: Any, tmp_path: Path) -> None:
    """Owe used to count the viewer's debts across the whole project, and briefs stacked
    29 unread on a bar nobody reads. Now owe = obligations you own, dim, red only when one
    is stale, absent at zero; briefs never renders."""
    out = _statusline(monkeypatch, tmp_path,
                      answer={"result": {**_COUNTS, "briefs": 29, "owed_here": 9,
                                         "owed_mine": 3, "stale_mine": 1}})
    assert "owe 3" in out and "owe 9" not in out and "briefs" not in out
    out0 = _statusline(monkeypatch, tmp_path,
                       answer={"result": {**_COUNTS, "owed_mine": 0, "stale_mine": 0}})
    assert "owe" not in out0


def _boundary_transcript(path: Path, *, used: int, boundary_ts: str) -> None:
    """A transcript with one compact_boundary at `boundary_ts` and a usage entry after it."""
    path.write_text(
        json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": boundary_ts})
        + "\n"
        + json.dumps({"type": "assistant",
                      "message": {"model": "claude-sonnet-5", "usage": {"input_tokens": used}}})
        + "\n")


def test_precompact_clears_every_once_per_life_marker(monkeypatch: Any, tmp_path: Path) -> None:
    """A background session keeps its id, and so its job dir, across compactions; the markers
    are facts about ONE life. Found live: a soft marker from weeks earlier
    muted every nudge for a session that then never settled and the seam never came."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(osiris_hook, "_post", lambda url, data, timeout=3: {"ok": True})
    monkeypatch.setattr("sys.stderr", type("F", (), {"write": lambda self, s: None,
                                                       "flush": lambda self: None})())
    jobs = tmp_path / "home" / ".claude" / "jobs" / "lifeclr1"
    jobs.mkdir(parents=True)
    for name in osiris_hook._LIFE_MARKERS:
        (jobs / name).touch()
    osiris_hook._cmd_precompact({"transcript_path": "/abs/t.jsonl",
                                 "session_id": "lifeclr1-0000-4000-8000-000000000000"})
    assert not any((jobs / name).exists() for name in osiris_hook._LIFE_MARKERS)


def test_stale_soft_marker_from_a_dead_life_does_not_mute_the_nudge(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """The stop hook treats a marker OLDER than the transcript's last compact_boundary as
    absent: the nudge fires again for the new life."""
    import os as _os
    t = tmp_path / "t.jsonl"
    _boundary_transcript(t, used=150000, boundary_ts="2026-09-07T12:00:00.000Z")
    phases: list[str] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        phases.append(data["phase"])
        if data["phase"] == "deliverable":
            return {"result": {"n": 0, "senders": [], "window": 200000, "bands": {}}}
        if data["phase"] == "offload":
            return {"result": {"missing": ["a decision"]}}
        return None

    monkeypatch.setattr(osiris_hook, "_missing_boxes", lambda boxes: ["a decision"])
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    out: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: out.append(s))
    jobs = tmp_path / "home" / ".claude" / "jobs" / "stalesft"
    jobs.mkdir(parents=True)
    soft = jobs / ".osiris_offload_blocked"
    soft.touch()
    old = 1_700_000_000  # 2023: long before the boundary
    _os.utime(soft, (old, old))
    hook = {"session_id": "stalesft-0000-4000-8000-000000000000", "cwd": "/x",
            "transcript_path": str(t)}
    assert osiris_hook._cmd_stop(hook) == 0
    assert out and "offload ritual" in out[0]            # the nudge fired again
    assert soft.stat().st_mtime > old                    # re-touched for THIS life


def test_self_compacted_marker_from_a_dead_life_does_not_mute_the_seam(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """Same law for the seam's own marker: after a compaction the next life can self-compact
    again, else every body would get exactly one seam per job dir, ever."""
    import os as _os
    t = tmp_path / "t.jsonl"
    _boundary_transcript(t, used=180000, boundary_ts="2026-09-07T12:00:00.000Z")
    with t.open("a") as fh:
        fh.write(_settle_lines("2026-09-07T13:00:00.000Z"))
    phases: list[str] = []

    def _fake_post(url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        phases.append(data["phase"])
        if data["phase"] == "deliverable":
            return {"result": {"n": 0, "senders": [], "window": 200000, "bands": {}}}
        if data["phase"] == "offload":
            return {"result": {}}
        if data["phase"] == "self_compact":
            return {"result": {"compacted": True}}
        return None

    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(osiris_hook, "_post", _fake_post)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: None)
    jobs = tmp_path / "home" / ".claude" / "jobs" / "staleslf"
    jobs.mkdir(parents=True)
    marker = jobs / ".osiris_self_compacted"
    marker.touch()
    old = 1_700_000_000
    _os.utime(marker, (old, old))
    hook = {"session_id": "staleslf-0000-4000-8000-000000000000", "cwd": "/x",
            "transcript_path": str(t)}
    assert osiris_hook._cmd_stop(hook) == 0
    assert phases.count("self_compact") == 1
    assert marker.stat().st_mtime > old
    # a marker written in THIS life (newer than the boundary) still holds
    assert osiris_hook._cmd_stop(hook) == 0
    assert phases.count("self_compact") == 1


# --- read (UserPromptSubmit): THE ZERO-TOKEN READ HOOK:
# the matcher, the act-word fall-through, and one full rendered-read round trip, subprocess
# mocked (never a real osiris CLI/MCP round trip, pure/no-DB, same discipline this whole
# file already keeps). -------------------------------------------------------------------

def test_parse_slash_read_matches_a_served_verb_and_splits_its_args() -> None:
    assert _parse_slash_read("/osiris") == ("osiris", [])
    assert _parse_slash_read("/search quorumlatch counter") == (
        "search", ["quorumlatch", "counter"])
    assert _parse_slash_read("  /roster --repo osiris  ") == ("roster", ["--repo", "osiris"])


def test_parse_slash_read_only_the_first_line_first_word() -> None:
    assert _parse_slash_read("not a slash command at all") is None
    assert _parse_slash_read("/") is None
    assert _parse_slash_read("/osiris\nplease also tell me about X") == ("osiris", [])
    assert _parse_slash_read("some prose that mentions /osiris mid-sentence") is None


def test_parse_slash_read_ignores_an_unserved_verb() -> None:
    """/seat, /launch, and every write-triangle face are deliberately NOT in
    _READ_HOOK_VERBS -- an act-shaped command always reaches the model."""
    assert _parse_slash_read("/seat roster") is None
    assert _parse_slash_read("/launch worker7") is None
    assert _parse_slash_read("/merge dupe into --evidence x") is None


def test_implies_an_act_catches_the_named_act_words() -> None:
    assert _implies_an_act(["settle"]) is True
    assert _implies_an_act(["--project", "osiris", "clear"]) is True
    assert _implies_an_act(["ack=123"]) is False  # not an exact token match, by design
    assert _implies_an_act([]) is False
    assert _implies_an_act(["--repo", "osiris"]) is False


def test_cmd_read_falls_through_on_an_act_implying_argument(monkeypatch: Any) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(osiris_hook.subprocess, "run",
                        lambda args, **kw: calls.append(args) or None)
    assert _cmd_read({"prompt": "/desk settle"}) == 0
    assert calls == []  # never even shelled out -- an act-word refuses before the subprocess


def test_cmd_read_falls_through_on_unmatched_prompt(monkeypatch: Any) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(osiris_hook.subprocess, "run",
                        lambda args, **kw: calls.append(args) or None)
    assert _cmd_read({"prompt": "what does this codebase do?"}) == 0
    assert calls == []


def test_cmd_read_falls_through_when_the_cli_subcommand_does_not_exist_yet(
    monkeypatch: Any,
) -> None:
    """/practices matches a verb this hook knows about, but its CLI subcommand (still on
    an unmerged branch as of this writing) may not exist on a given machine -- a
    nonzero exit from an unrecognized subcommand is a clean fall-through, never a crash
    or a stray block."""
    import subprocess as _subprocess

    def _fake_run(args: list[str], **kw: Any) -> Any:
        return _subprocess.CompletedProcess(args, returncode=2, stdout="", stderr="")

    monkeypatch.setattr(osiris_hook.subprocess, "run", _fake_run)
    assert _cmd_read({"prompt": "/practices list"}) == 0


def test_cmd_read_falls_through_on_subprocess_timeout(monkeypatch: Any) -> None:
    import subprocess as _subprocess

    def _fake_run(args: list[str], **kw: Any) -> Any:
        raise _subprocess.TimeoutExpired(cmd=args, timeout=8)

    monkeypatch.setattr(osiris_hook.subprocess, "run", _fake_run)
    assert _cmd_read({"prompt": "/osiris"}) == 0


def test_cmd_read_mail_falls_through_with_no_project_baked_in(monkeypatch: Any) -> None:
    """`/mail` needs OSIRIS_HOOK_PROJECT (baked at onboarding time, merge_settings(...,
    reads=True, project=...)) -- unset, it degrades to a clean fall-through rather than
    guessing a project."""
    monkeypatch.delenv("OSIRIS_HOOK_PROJECT", raising=False)
    calls: list[list[str]] = []
    monkeypatch.setattr(osiris_hook.subprocess, "run",
                        lambda args, **kw: calls.append(args) or None)
    assert _cmd_read({"prompt": "/mail"}) == 0
    assert calls == []


def _capture_mail_read(monkeypatch: Any, hook: dict[str, Any]) -> tuple[list[str], list[str]]:
    import subprocess as _subprocess

    seen: list[str] = []
    printed: list[str] = []

    def _fake_run(args: list[str], **kw: Any) -> Any:
        seen.extend(args)
        return _subprocess.CompletedProcess(args, returncode=0, stdout='{"messages": []}\n',
                                            stderr="")

    monkeypatch.setattr(osiris_hook.subprocess, "run", _fake_run)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))
    assert _cmd_read(hook) == 0
    return seen, printed


def test_cmd_read_mail_reads_the_sessions_own_mailbox_not_just_the_project(
    monkeypatch: Any,
) -> None:
    """The hook names the caller's own session so the server answers with that session's
    mailbox (direct mail, held seats, broadcasts); the project is only the fallback."""
    monkeypatch.setenv("OSIRIS_HOOK_PROJECT", "osiris")
    seen, printed = _capture_mail_read(monkeypatch, {
        "prompt": "/mail", "session_id": "sessnid1-0000-4000-8000-000000000000"})
    assert seen == [osiris_hook._OSIRIS_BIN, "inbox", "--session",
                    "sessnid1-0000-4000-8000-000000000000", "--project", "osiris", "--json"]
    assert len(printed) == 1


def test_cmd_read_mail_serves_a_session_even_with_no_project_baked_in(
    monkeypatch: Any,
) -> None:
    monkeypatch.delenv("OSIRIS_HOOK_PROJECT", raising=False)
    seen, printed = _capture_mail_read(monkeypatch, {
        "prompt": "/mail", "session_id": "sessnid1-0000-4000-8000-000000000000"})
    assert seen == [osiris_hook._OSIRIS_BIN, "inbox", "--session",
                    "sessnid1-0000-4000-8000-000000000000", "--json"]
    assert len(printed) == 1


def test_cmd_read_mail_with_only_a_project_still_serves_and_names_no_session(
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("OSIRIS_HOOK_PROJECT", "osiris")
    seen, _printed = _capture_mail_read(monkeypatch, {"prompt": "/mail"})
    assert seen == [osiris_hook._OSIRIS_BIN, "inbox", "--project", "osiris", "--json"]


def test_mail_reaches_claude_with_the_mailbox_and_is_never_blocked(monkeypatch: Any) -> None:
    # blocked, it showed "operation blocked by hook" over cut-off lines: it looked broken
    monkeypatch.setenv("OSIRIS_HOOK_PROJECT", "osiris")
    _seen, printed = _capture_mail_read(monkeypatch, {
        "prompt": "/mail", "session_id": "sessnid1-0000-4000-8000-000000000000"})
    answer = json.loads(printed[0])
    assert "decision" not in answer and "reason" not in answer
    assert "0 waiting" in answer["hookSpecificOutput"]["additionalContext"]


def test_the_mailbox_text_lists_every_message_and_stays_within_the_limit() -> None:
    one = {"id": 1, "from": "agent:x", "grade": "ask", "when": "2026-12-23", "body": "y" * 5000}
    text = osiris_hook._mail_context(json.dumps(
        {"messages": [{**one, "id": i} for i in range(1, 31)]}))
    assert text is not None and len(text) < 10_000
    assert all(f"message {i} (ask)" in text for i in range(1, 31)) and "(cut)" in text
    assert osiris_hook._mail_context("not json") is None


def test_cmd_read_renders_a_matched_verb_as_a_block_decision(monkeypatch: Any) -> None:
    """THE FULL ROUND TRIP: a served verb with no act-word shells out to `osiris <verb>
    --text`, and a clean render becomes {"decision": "block", "reason": <rendered text>}
    -- shown on screen, never reaching the model (the whole point of #92)."""
    import subprocess as _subprocess

    seen: dict[str, Any] = {}

    def _fake_run(args: list[str], **kw: Any) -> Any:
        seen["args"] = args
        return _subprocess.CompletedProcess(
            args, returncode=0, stdout="osiris: 3 open — oldest: Thoth\n", stderr="")

    printed: list[str] = []
    monkeypatch.setattr(osiris_hook.subprocess, "run", _fake_run)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))
    assert _cmd_read({"prompt": "/osiris"}) == 0
    assert seen["args"] == [osiris_hook._OSIRIS_BIN, "status", "--text"]
    assert len(printed) == 1
    payload = json.loads(printed[0])
    assert payload["decision"] == "block" and payload["reason"] == (
        "/osiris worked. Osiris answered it directly, without using Claude:\n"
        "osiris: 3 open — oldest: Thoth")
    assert payload["suppressOriginalPrompt"] is True  # else it reads as a prompt thrown away


def test_cmd_read_search_joins_its_words_into_one_query_arg(monkeypatch: Any) -> None:
    import subprocess as _subprocess

    seen: dict[str, Any] = {}

    def _fake_run(args: list[str], **kw: Any) -> Any:
        seen["args"] = args
        return _subprocess.CompletedProcess(args, returncode=0, stdout="1 hit\n", stderr="")

    monkeypatch.setattr(osiris_hook.subprocess, "run", _fake_run)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: None)
    assert _cmd_read({"prompt": "/search quorumlatch counter"}) == 0
    assert seen["args"] == [
        osiris_hook._OSIRIS_BIN, "search", "quorumlatch counter", "--text"]


def test_cmd_read_inspect_shells_out_to_the_real_inspect_aggregator_not_dossier(
    monkeypatch: Any,
) -> None:
    """`osiris inspect` landed on main more recently, so the
    read hook's /inspect matcher now serves off the real aggregator (dossier + the
    events/chain/candidates flags this bare-ref-only hook never passes through, same
    discipline as every other ref-taking verb here), not the flat `dossier` form it was
    scoped to before that branch merged."""
    import subprocess as _subprocess

    seen: dict[str, Any] = {}

    def _fake_run(args: list[str], **kw: Any) -> Any:
        seen["args"] = args
        return _subprocess.CompletedProcess(args, returncode=0, stdout="inspect · x\n",
                                            stderr="")

    monkeypatch.setattr(osiris_hook.subprocess, "run", _fake_run)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: None)
    assert _cmd_read({"prompt": "/inspect agent:ad1a1cb0"}) == 0
    assert seen["args"] == [
        osiris_hook._OSIRIS_BIN, "inspect", "agent:ad1a1cb0", "--text"]


def test_cmd_read_ref_verb_with_no_ref_falls_through(monkeypatch: Any) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(osiris_hook.subprocess, "run",
                        lambda args, **kw: calls.append(args) or None)
    assert _cmd_read({"prompt": "/inspect"}) == 0
    assert calls == []


def test_cmd_read_falls_through_on_an_unhandled_flag_rather_than_serving_unscoped(
    monkeypatch: Any,
) -> None:
    """`/roster --repo osiris` must never silently render the BARE (unscoped) roster --
    a flag this hook doesn't itself pass through falls all the way to the model, which
    reads it correctly, rather than the hook guessing at a scope by dropping it."""
    calls: list[list[str]] = []
    monkeypatch.setattr(osiris_hook.subprocess, "run",
                        lambda args, **kw: calls.append(args) or None)
    assert _cmd_read({"prompt": "/roster --repo osiris"}) == 0
    assert calls == []


def test_cmd_read_practices_list_is_served_practices_show_is_not(monkeypatch: Any) -> None:
    """The spec names `/practices list` specifically, never `show <ref>`: the
    hook accepts the bare form and an explicit `list`, refuses (falls through) anything
    else, even though `osiris practices` itself is still a not-yet-merged CLI subcommand
    (a nonzero exit from the real thing would ALSO fall through, per the earlier test)."""
    import subprocess as _subprocess

    seen: list[list[str]] = []

    def _fake_run(args: list[str], **kw: Any) -> Any:
        seen.append(args)
        return _subprocess.CompletedProcess(args, returncode=0, stdout="5 practices\n",
                                            stderr="")

    monkeypatch.setattr(osiris_hook.subprocess, "run", _fake_run)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: None)
    assert _cmd_read({"prompt": "/practices list"}) == 0
    assert seen == [[osiris_hook._OSIRIS_BIN, "practices", "list", "--text"]]

    seen.clear()
    assert _cmd_read({"prompt": "/practices"}) == 0
    assert seen == [[osiris_hook._OSIRIS_BIN, "practices", "--text"]]

    seen.clear()
    assert _cmd_read({"prompt": "/practices show abc12345"}) == 0
    assert seen == []


def test_cmd_read_blank_render_is_a_clean_fall_through(monkeypatch: Any) -> None:
    """A door that exists but returns nothing renderable is still a fall-through, never
    an empty block decision shown on screen."""
    import subprocess as _subprocess

    def _fake_run(args: list[str], **kw: Any) -> Any:
        return _subprocess.CompletedProcess(args, returncode=0, stdout="   \n", stderr="")

    printed: list[str] = []
    monkeypatch.setattr(osiris_hook.subprocess, "run", _fake_run)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))
    assert _cmd_read({"prompt": "/backlog"}) == 0
    assert printed == []


# --- settle-gate (PreToolUse) + the PreCompact fallback: THE MECHANICAL SETTLE.
# _post is monkeypatched throughout (pure/no-DB, same discipline this
# whole file already keeps for /stop round trips). ------------------------------------

def _hook_with_pct(pct: int, **extra: Any) -> dict[str, Any]:
    return {"tool_name": "Bash", "session_id": "settlegate-0000-4000-8000-000000000000",
            "cwd": "/repo", "context_window": {"used_percentage": pct}, **extra}


def test_settle_gate_allows_below_the_mechanical_line(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    calls: list[Any] = []
    monkeypatch.setattr(osiris_hook, "_post", lambda *a, **k: calls.append(1) or None)
    printed: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))
    assert _cmd_settle_gate(_hook_with_pct(64)) == 0
    assert printed == []
    assert calls == []  # never even probes settle state below the line


def test_settle_gate_allowlisted_tool_always_permitted(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    calls: list[Any] = []
    monkeypatch.setattr(osiris_hook, "_post", lambda *a, **k: calls.append(1) or None)
    printed: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))
    hook = _hook_with_pct(90, tool_name="mcp__osiris__settle")
    assert _cmd_settle_gate(hook) == 0
    assert printed == []
    assert calls == []


def test_settle_gate_inbox_peek_permitted_inbox_non_peek_refused(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(osiris_hook, "_post",
                        lambda *a, **k: {"result": {"decisions recorded this session": False}})
    printed: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))
    peek = _hook_with_pct(90, tool_name="mcp__osiris__inbox", tool_input={"peek": True})
    assert _cmd_settle_gate(peek) == 0
    assert printed == []
    non_peek = _hook_with_pct(90, tool_name="mcp__osiris__inbox", tool_input={"peek": False})
    assert _cmd_settle_gate(non_peek) == 0
    assert len(printed) == 1


def test_settle_gate_refuses_past_the_line_when_unsettled(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(osiris_hook, "_post",
                        lambda *a, **k: {"result": {"decisions recorded this session": False,
                                                    "threads trued this session": True}})
    printed: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))
    assert _cmd_settle_gate(_hook_with_pct(70)) == 0
    assert len(printed) == 1
    payload = json.loads(printed[0])
    out = payload["hookSpecificOutput"]
    assert out["hookEventName"] == "PreToolUse"
    assert out["permissionDecision"] == "deny"
    assert "settle first: context 70% ≥ 65%" in out["permissionDecisionReason"]
    assert "Call settle()" in out["permissionDecisionReason"]


def test_settle_gate_permits_past_the_line_once_settled(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(osiris_hook, "_post",
                        lambda *a, **k: {"result": {"decisions recorded this session": True,
                                                    "threads trued this session": True}})
    printed: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))
    assert _cmd_settle_gate(_hook_with_pct(70)) == 0
    assert printed == []


def test_settle_gate_fails_open_on_a_probe_failure(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(osiris_hook, "_post", lambda *a, **k: None)  # the network-down shape
    printed: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))
    assert _cmd_settle_gate(_hook_with_pct(90)) == 0
    assert printed == []


def test_settle_gate_logs_every_call_allow_or_refuse(tmp_path: Path, monkeypatch: Any) -> None:
    """The PreCompact fallback's own 'last 10 tool calls' needs the session's REAL
    activity, logged on every fire -- not just the ones that end up refused."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(osiris_hook, "_post", lambda *a, **k: None)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: None)
    sid = "logtest0-0000-4000-8000-000000000000"
    _cmd_settle_gate({"tool_name": "Read", "session_id": sid, "cwd": "/repo",
                      "context_window": {"used_percentage": 10}})
    _cmd_settle_gate({"tool_name": "Bash", "session_id": sid, "cwd": "/repo",
                      "context_window": {"used_percentage": 10}})
    logged = osiris_hook._read_call_log(sid)
    assert logged == ["Read", "Bash"]


def test_settle_gate_call_log_caps_at_ten(tmp_path: Path, monkeypatch: Any) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(osiris_hook, "_post", lambda *a, **k: None)
    monkeypatch.setattr("builtins.print", lambda s="", **kw: None)
    sid = "captest0-0000-4000-8000-000000000000"
    for i in range(15):
        _cmd_settle_gate({"tool_name": f"Tool{i}", "session_id": sid, "cwd": "/repo",
                          "context_window": {"used_percentage": 10}})
    logged = osiris_hook._read_call_log(sid)
    assert logged == [f"Tool{i}" for i in range(5, 15)]


def test_precompact_fallback_mints_a_machine_handoff_when_unsettled(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(osiris_hook, "_post",
                        lambda *a, **k: {"result": {"decisions recorded this session": False}})
    monkeypatch.setattr(osiris_hook, "_git_status_porcelain", lambda *a, **k: " M foo.py\n")
    sid = "precompact0-0000-4000-8000-00000000000"
    monkeypatch.setattr(osiris_hook, "_read_call_log", lambda s: ["Read", "Edit"])
    seen: list[list[str]] = []

    def _fake_run(args: list[str], **kw: Any) -> Any:
        seen.append(args)
        import subprocess as _sp
        return _sp.CompletedProcess(args, returncode=0, stdout="{}", stderr="")

    monkeypatch.setattr(osiris_hook.subprocess, "run", _fake_run)
    hook = {"session_id": sid, "cwd": "/repo", "transcript_path": ""}
    assert _cmd_precompact(hook) == 0
    assert len(seen) == 1
    args = seen[0]
    assert args[0] == osiris_hook._OSIRIS_BIN
    assert args[1] == "settle"
    assert args[2] == "--decisions"
    payload = json.loads(args[3])
    assert len(payload) == 1
    item = payload[0]
    assert item["is_handoff"] is True
    assert "MACHINE-MINTED" in item["summary"]
    assert "Read, Edit" in item["rationale"]
    assert "foo.py" in item["rationale"]


def test_precompact_fallback_stays_silent_when_already_settled(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(osiris_hook, "_post",
                        lambda *a, **k: {"result": {"decisions recorded this session": True}})
    seen: list[list[str]] = []
    monkeypatch.setattr(osiris_hook.subprocess, "run",
                        lambda args, **kw: seen.append(args) or None)
    hook = {"session_id": "settled00-0000-4000-8000-000000000000", "cwd": "/repo",
            "transcript_path": ""}
    assert _cmd_precompact(hook) == 0
    assert seen == []


def test_the_note_before_a_compaction_says_what_the_last_settle_does_not_cover(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(osiris_hook, "_post",
                        lambda *a, **k: {"result": {"decisions recorded this session": True}})
    seen: list[list[str]] = []
    monkeypatch.setattr(osiris_hook.subprocess, "run",
                        lambda args, **kw: seen.append(args)
                        or subprocess.CompletedProcess(args, 0, stdout="", stderr=""))
    t = tmp_path / "t.jsonl"
    hook = {"session_id": "settled00-0000-4000-8000-000000000000", "cwd": "/repo",
            "transcript_path": str(t)}
    t.write_text(_settle_lines())
    assert _cmd_precompact(hook) == 0
    notes = [a for a in seen if "--decisions" in a]
    assert notes == []
    t.write_text(_settle_lines() + _call("Edit") + _asked("One thing more"))
    assert _cmd_precompact(hook) == 0
    (note,) = json.loads([a for a in seen if "--decisions" in a][0][3])
    assert note["summary"].startswith("MACHINE-MINTED FALLBACK HANDOFF: work after the last "
                                      "settle (10:00 UTC) is in no hand-over")
    assert "The hand-over of 10:00 UTC stands: read it first" in note["rationale"]
    assert "1 tool call and 1 new message" in note["rationale"]


# --- /mail with fyi rows and the ack act: through a real (fake) CLI -----------------------------

def _fake_cli(tmp_path: Path, canned: str) -> tuple[str, Path]:
    """A tiny executable standing in for `osiris`: prints canned text and logs its argv."""
    log = tmp_path / "argv.log"
    script = tmp_path / "osiris"
    script.write_text(
        "#!/usr/bin/env python3\n"
        "import sys\n"
        f"open({str(log)!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n"
        f"print({canned!r})\n")
    script.chmod(0o755)
    return str(script), log


def test_mail_serves_the_fyi_rows_the_cli_prints_and_never_acks(
    tmp_path: Path, monkeypatch: Any,
) -> None:
    canned = json.dumps({"messages": [{"id": 7, "from": "deploy:disconnect-warning",
                                       "grade": "fyi", "body": "osiris-mcp is back up."}]})
    binary, log = _fake_cli(tmp_path, canned)
    monkeypatch.setattr(osiris_hook, "_OSIRIS_BIN", binary)
    monkeypatch.setenv("OSIRIS_HOOK_PROJECT", "osiris")
    printed: list[str] = []
    monkeypatch.setattr("builtins.print", lambda s="", **kw: printed.append(s))

    hook = {"prompt": "/mail", "session_id": "sessnid1-0000-4000-8000-000000000000"}
    assert _cmd_read(hook) == 0

    text = json.loads(printed[0])["hookSpecificOutput"]["additionalContext"]
    assert "message 7 (fyi) from deploy:disconnect-warning" in text
    assert "osiris-mcp is back up." in text
    argv = log.read_text()
    assert "inbox" in argv and "--json" in argv and "--ack" not in argv


def test_mail_ack_is_an_act_the_hook_never_serves(tmp_path: Path, monkeypatch: Any) -> None:
    binary, log = _fake_cli(tmp_path, "should never run")
    monkeypatch.setattr(osiris_hook, "_OSIRIS_BIN", binary)
    monkeypatch.setenv("OSIRIS_HOOK_PROJECT", "osiris")
    for prompt in ("/mail ack", "/mail ack all-fyi", "/mail --ack all-fyi", "/mail --ack 3,5"):
        hook = {"prompt": prompt, "session_id": "sessnid1-0000-4000-8000-000000000000"}
        assert _cmd_read(hook) == 0
    assert not log.exists()   # the CLI was never even run


# --- the settle and compaction lines, by the harness's own count ---------------------------

_SID = "abcdef12-0000-4000-8000-000000000000"


class _Life:
    """One session on disk: a transcript, the status line last drawn for it, and its boxes."""

    def __init__(self, monkeypatch: Any, tmp_path: Path, *, shown: int | None,
                 boxes: dict[str, Any], tokens: int = 250_000, mail: int = 0) -> None:
        self.home = tmp_path / "home"
        self.renders = tmp_path / "renders"
        self.renders.mkdir(parents=True)
        self.transcript = tmp_path / "t.jsonl"
        self.transcript.write_text(json.dumps({
            "type": "assistant", "message": {"model": "claude-opus-5-6",
                                             "usage": {"input_tokens": tokens}}}) + "\n")
        self.boxes, self.mail, self.calls, self.out = boxes, mail, [], []
        monkeypatch.setenv("OSIRIS_STATUSLINE_RENDER_DIR", str(self.renders))
        monkeypatch.setattr(Path, "home", lambda: self.home)
        monkeypatch.setattr(osiris_hook, "_post", self._post)
        monkeypatch.setattr(osiris_hook, "_swap_confession", lambda hook: None)
        monkeypatch.setattr("builtins.print", lambda s="", **kw: self.out.append(s))
        if shown is not None:
            self.show(shown)

    def add(self, lines: str) -> None:
        with self.transcript.open("a") as fh:
            fh.write(lines)

    def show(self, pct: int, *, ts: float | None = None) -> None:
        sig = json.dumps(["/x", "claude-opus-5-6", pct, 1_000_000, [1, 2], ""])
        (self.renders / f"{_SID}.json").write_text(
            json.dumps({"ts": time.time() if ts is None else ts, "sig": sig, "out": ""}))

    def _post(self, url: str, data: dict[str, Any], timeout: int = 3) -> dict[str, Any] | None:
        self.calls.append(data["phase"])
        if data["phase"] == "deliverable":
            return {"result": {"n": self.mail, "senders": [], "window": 1_000_000, "bands": {},
                               "blocking_ids": []}}
        if data["phase"] == "offload":
            return {"result": self.boxes}
        if data["phase"] == "self_compact":
            self.pct = data["pct"]
            return {"result": {"compacted": True}}
        return None

    def hook(self, **more: Any) -> dict[str, Any]:
        return {"session_id": _SID, "cwd": "/x", "transcript_path": str(self.transcript)} | more

    def stop(self, **more: Any) -> str:
        self.out.clear()
        self.calls.clear()
        _cmd_stop(self.hook(**more))
        return str(json.loads(self.out[0])["reason"]) if self.out else ""

    def gate(self, tool: str = "Bash", **tool_input: Any) -> bool:
        self.out.clear()
        _cmd_settle_gate(self.hook(tool_name=tool, tool_input=tool_input))
        return bool(self.out)


def test_the_fill_is_the_harness_s_own_not_tokens_over_the_reported_window(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    """250,000 tokens of a reported 1,000,000 is 25%, but the harness compacts this model near
    368,000 and shows 68%."""
    life = _Life(monkeypatch, tmp_path, shown=68, boxes={"decisions": False})
    assert osiris_hook._offload_pct(life.hook(), 1_000_000) == (68, False)
    assert "68% full" in life.stop()


def test_a_guessed_window_never_raises_the_harness_s_figure(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    life = _Life(monkeypatch, tmp_path, shown=27, boxes={"decisions": False}, tokens=190_000)
    monkeypatch.setattr(osiris_hook, "_own_pct", lambda hook, hint: (95, hint is None))
    assert osiris_hook._offload_pct(life.hook(), None) == (27, False)
    assert osiris_hook._offload_pct(life.hook(), 200_000) == (95, False)  # known: it counts
    assert not life.gate(command="ls")


def test_a_status_line_from_before_the_last_compaction_is_not_used(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    life = _Life(monkeypatch, tmp_path, shown=None, boxes={"decisions": False})
    life.show(92, ts=1_700_000_000.0)
    with life.transcript.open("a") as fh:
        fh.write(json.dumps({"type": "system", "subtype": "compact_boundary",
                             "timestamp": "2026-12-24T10:00:00.000Z"}) + "\n")
    assert osiris_hook._harness_pct(life.hook()) is None
    life.show(12, ts=1_700_000_000.0)
    assert osiris_hook._harness_pct(life.hook()) == 12  # below every line: nothing acts on it


def test_a_settled_session_past_the_line_is_compacted_at_the_end_of_a_forced_turn_too(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    life = _Life(monkeypatch, tmp_path, shown=74, boxes={"decisions": True, "orders": None})
    life.add(_settle_lines())
    assert life.stop(stop_hook_active=True) == ""
    assert "self_compact" in life.calls and life.pct == 74
    assert life.stop() == "" and "self_compact" not in life.calls  # once a life


def _call(name: str, call: str = "w1", at: str = "2026-12-24T10:05:00.000Z", **given: Any) -> str:
    return json.dumps({"type": "assistant", "timestamp": at, "message": {"content": [
        {"type": "tool_use", "id": call, "name": name, "input": given}]}}) + "\n"


def _asked(words: str, **more: Any) -> str:
    return json.dumps({"type": "user", "timestamp": "2026-12-24T10:06:00.000Z",
                       "message": {"content": words}, **more}) + "\n"


@pytest.mark.parametrize(("after", "words"), [
    ("", ""),
    (_call("Read") + _call("mcp__osiris__inbox") + _call("ToolSearch"), ""),
    (_call("mcp__osiris__thread", action="annotate"), ""),
    (_asked("Stop hook feedback: go on", isMeta=True) + _asked("<command-name>/x")
     + _asked("<task-notification>done") + _asked("\u250c\u2500 osiris mail"), ""),
    (_call("Edit"), "1 tool call"),
    (_call("mcp__osiris__record_decision") + _call("Bash", command="make"), "2 tool calls"),
    (_asked("One thing more"), ""),         # a message alone: unread mail, not work
    (_call("mcp__osiris__team") + _call("mcp__osiris__roster") + _call("mcp__osiris__backlog")
     + _call("mcp__osiris__practices") + _call("mcp__osiris__dossier"), ""),
    (_call("mcp__osiris__send") + _asked("And this"), "1 tool call and 1 new message"),
    (_settle_lines("2026-12-24T11:00:00.000Z", complete=False, call="t2") + _call("Edit"),
     "1 tool call"),
    (_call("Edit") + _settle_lines("2026-12-24T11:00:00.000Z", call="t2"), ""),
])
def test_what_came_after_the_last_complete_settle(tmp_path: Path, after: str, words: str) -> None:
    t = tmp_path / "t.jsonl"
    copy = json.loads(_call("Edit")) | {"type": "api-request-blob"}     # not a call of its own
    t.write_text(_call("Edit") + _settle_lines() + json.dumps(copy) + "\n" + after)
    got = osiris_hook._uncovered(osiris_hook._since_settle(str(t)))
    assert got == (f"since the settle at 10:00 UTC: {words}" if words else "")


def test_a_settle_on_the_command_line_counts_and_one_of_an_earlier_life_does_not(
    tmp_path: Path,
) -> None:
    t = tmp_path / "t.jsonl"
    t.write_text(_call("Bash", call="b1", command="osiris settle --standing-orders unchanged")
                 + json.dumps({"type": "user", "message": {"content": [
                     {"type": "tool_result", "tool_use_id": "b1",
                      "content": [{"type": "text", "text": "  complete     yes\n"}]}]}}) + "\n")
    assert osiris_hook._uncovered(osiris_hook._since_settle(str(t))) == ""
    with t.open("a") as fh:
        fh.write(json.dumps({"type": "system", "subtype": "compact_boundary"}) + "\n")
    assert osiris_hook._uncovered(osiris_hook._since_settle(str(t))) == \
        "no complete settle in this life"
    assert osiris_hook._since_settle(str(tmp_path / "gone")) is None


def test_no_compaction_is_sent_until_a_settle_covers_the_newest_work(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    life = _Life(monkeypatch, tmp_path, shown=74, boxes={"decisions": True})
    life.add(_settle_lines() + _call("Edit"))
    said = life.stop()
    assert "since the settle at 10:00 UTC: 1 tool call" in said and "settle() once more" in said
    assert "self_compact" not in life.calls
    assert life.stop() == "" and "self_compact" not in life.calls     # said once, still held
    life.add(_settle_lines("2026-12-24T11:00:00.000Z", call="t2"))
    assert life.stop(stop_hook_active=True) == "" and "self_compact" in life.calls


def test_a_habit_of_working_after_each_settle_cannot_loop_and_at_85_it_goes_anyway(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    life = _Life(monkeypatch, tmp_path, shown=74, boxes={"decisions": True})
    said = []
    for n in range(5):
        life.add(_settle_lines(f"2026-12-24T1{n}:00:00.000Z", call=f"s{n}") + _call("Edit"))
        said.append(bool(life.stop(stop_hook_active=n > 0)))
    assert said == [True, True, False, False, False] and "self_compact" not in life.calls
    life.show(84)
    assert life.stop() == "" and "self_compact" not in life.calls
    life.show(85)       # the program would soon do it by itself: now it goes all the same
    assert life.stop() == "" and "self_compact" in life.calls


def test_an_unsettled_session_is_never_compacted(monkeypatch: Any, tmp_path: Path) -> None:
    life = _Life(monkeypatch, tmp_path, shown=90, boxes={"decisions": False})
    life.stop()
    life.stop(stop_hook_active=True)
    assert "self_compact" not in life.calls


def test_the_nudge_comes_again_as_the_context_fills_and_never_twice_at_one_fill(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    life = _Life(monkeypatch, tmp_path, shown=61, boxes={"standing orders": False})
    said = []
    for pct in (61, 61, 64, 66, 70, 71, 85, 86, 89, 90, 95, 95):
        life.show(pct)
        if life.stop():
            said.append(pct)
    assert said == [61, 66, 71, 85, 90, 95]
    assert "standing_orders='unchanged'" in (life.show(100) or life.stop())


def test_the_gate_measures_refuses_and_leaves_every_way_to_settle_open(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    life = _Life(monkeypatch, tmp_path, shown=66, boxes={"decisions": False})
    assert life.gate(command="ls")
    assert "decisions" in life.out[0] and "osiris settle" in life.out[0]
    for command in ("osiris settle", ".venv/bin/osiris settle --decisions "
                    "'[{\"summary\": \"a; b | c $x\"}]'", "git add -A", 'git commit -m "a; b"'):
        assert not life.gate(command=command), command
    for command in ("osiris settle; rm -rf x", 'git commit -m "$(rm x)"', "osiris deploy",
                    "git push", "git add x && make"):
        monkeypatch.setattr(osiris_hook, "_gate_refusals", lambda *a, **k: 1)
        assert life.gate(command=command), command
    assert not life.gate("ToolSearch", query="select:mcp__osiris__settle")
    assert not life.gate("Edit", file_path="/office/charter.md")
    assert life.gate("Edit", file_path="/repo/a.py")


def test_the_gate_stands_aside_for_a_session_that_cannot_settle(
    monkeypatch: Any, tmp_path: Path,
) -> None:
    life = _Life(monkeypatch, tmp_path, shown=80, boxes={"decisions": False})
    refused = [life.gate(command="ls") for _ in range(12)]
    assert refused == [True] * osiris_hook._SETTLE_GATE_TRIES + [False] * 4
    osiris_hook._clear_life_markers(life.home / ".claude" / "jobs" / _SID[:8])
    assert life.gate(command="ls")  # a new life counts from nothing


def test_below_the_line_or_settled_the_gate_is_silent(monkeypatch: Any, tmp_path: Path) -> None:
    life = _Life(monkeypatch, tmp_path, shown=64, boxes={"decisions": False})
    assert not life.gate(command="ls") and life.calls == []
    life.show(80)
    life.boxes = {"decisions": True}
    assert not life.gate(command="ls")
