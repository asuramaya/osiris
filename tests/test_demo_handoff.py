"""The handoff demo, run for real where both programs are installed (never in CI): Claude Code
and Crush, OpenCode or Codex, each started fresh, carry on each other's work through a
throwaway server."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import demo_handoff  # noqa: E402
from handoff_stack import throwaway_stack  # noqa: E402
from scripted_model import _last_result  # noqa: E402

_CLAUDE = shutil.which("claude")
_OTHERS = {kind: find() for kind, find in demo_handoff.FIND.items()}


def test_the_scripted_model_reads_results_in_every_format() -> None:
    assert _last_result([{"role": "user", "content": "hi"}]) is None
    assert _last_result([{"role": "tool", "content": "one"}]) == "one"
    assert _last_result([{"type": "function_call_output",
                          "output": "Wall time: 0.1 seconds\nOutput:\nthree"}]) == "three"
    assert _last_result([{"role": "user", "content": [
        {"type": "tool_result", "content": [{"type": "text", "text": "two"}]}]}]) == "two"


@pytest.mark.parametrize("kind", sorted(_OTHERS))
def test_each_program_carries_on_the_others_work(
    kind: str, stack_dsn: str, redis_url: str,
) -> None:
    other = _OTHERS[kind]
    if not (other and _CLAUDE):
        pytest.skip("needs both programs installed")
    with throwaway_stack(dsn=stack_dsn, redis_url=redis_url) as stack:
        entries = demo_handoff.play(stack, other, str(_CLAUDE), say=lambda _: None, kind=kind)
    wrote = {(e["what"], e["harness"], e["model"]) for e in entries}
    for harness, model in (("claude-code", demo_handoff.CLAUDE_MODEL),
                           (kind, demo_handoff.OTHERS[kind][1])):
        assert {("decision", harness, model), ("promise", harness, model),
                ("handoff", harness, model)} <= wrote
