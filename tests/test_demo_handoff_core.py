# ruff: noqa: E501
"""The handoff demo on the SMALL profile (nine tools), run for real where both programs are installed (never in CI):
Claude Code and Crush, each started fresh, carry on each other's work through a throwaway server that lists only the
core tools; the handoff Crush leaves is written with kind='handoff' and the next session finds it as one."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import demo_handoff  # noqa: E402
import demo_handoff_core  # noqa: E402
from handoff_stack import throwaway_stack  # noqa: E402

_CRUSH, _CLAUDE = demo_handoff.find_crush(), shutil.which("claude")


@pytest.mark.skipif(not (_CRUSH and _CLAUDE), reason="needs both programs installed")
def test_each_program_carries_on_the_others_work_on_the_small_profile(
    monkeypatch: pytest.MonkeyPatch, stack_dsn: str, redis_url: str,
) -> None:
    monkeypatch.setattr(demo_handoff, "second_session", demo_handoff_core.second_session)
    monkeypatch.setattr(demo_handoff, "third_session", demo_handoff_core.third_session)
    monkeypatch.setattr(demo_handoff, "_config_crush", demo_handoff_core._config_crush)
    with throwaway_stack(dsn=stack_dsn, redis_url=redis_url, **demo_handoff_core.CORE) as stack:
        entries = demo_handoff.play(stack, str(_CRUSH), str(_CLAUDE), say=lambda _: None)
    wrote = {(e["what"], e["harness"], e["model"]) for e in entries}
    for harness, model in (("claude-code", demo_handoff.CLAUDE_MODEL), ("crush", demo_handoff.CRUSH_MODEL)):
        assert {("decision", harness, model), ("promise", harness, model)} <= wrote
    assert ("handoff", "claude-code", demo_handoff.CLAUDE_MODEL) in wrote          # left through settle
    crush_handoff = [e for e in entries if e["harness"] == "crush" and e["summary"].startswith("HANDOFF")]
    assert len(crush_handoff) == 1        # left with record_decision(kind='handoff'); the third session found it by orient as a handoff
