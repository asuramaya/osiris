# ruff: noqa: E501
"""What a newcomer reads back from the small profile, through real Claude Code on a throwaway server:
every first mistake is answered in one sentence that names a tool the small profile has, no answer
carries the words of the full server, and orient stays small on a heavy project."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

CORE_TOOLS = ("mount", "orient", "record_decision", "open_thread", "thread", "recall", "search", "settle", "acknowledge")
FULL_WORDS = ("repo=", "PreToolUse", "osiris_hook", "unfiled", "fleet", "co_agents", "claim_name", "seat", "job_dir_missing", "run_composition", "prior_art", "Thread ")
needs_claude = pytest.mark.skipif(not shutil.which("claude"), reason="Claude Code is not installed")


@needs_claude
def test_first_answers_of_the_small_profile_use_only_its_own_words_and_every_error_says_what_to_call_next() -> None:
    import measure_core_answers as m

    rows = m.collect(str(shutil.which("claude")))
    errors, orients = [], []
    for tool, _args, answer in rows:
        for word in FULL_WORDS:
            assert word not in answer, (tool, word, answer[:300])
        got = json.loads(answer)
        if "error" in got:
            errors.append(got["error"])
            assert any(f"Call {t}" in got["error"] for t in CORE_TOOLS), (tool, got)
            assert len(got["error"]) < 160 and got["error"].count(". ") <= 1, (tool, got)
        if tool == "orient" and "error" not in got:
            orients.append(len(answer))
    assert len(errors) >= 9                                  # the first mistakes of the walk, all answered and none written
    assert max(orients) < 6000, orients
    bad = next(json.loads(a) for t, _x, a in rows if t == "settle" and "rejected" in a)
    assert bad["complete"] is False and bad["rejected"][0]["item"]["summary"] == "" and bad["accepted"]["decisions"]   # the bad one handed back, the good one written


@needs_claude
def test_orient_on_a_heavy_project_is_under_six_thousand_characters_and_counts_what_it_left_out() -> None:
    import measure_core_answers as m

    rows = m.collect(str(shutil.which("claude")), heavy=True)
    answer = next(a for t, _x, a in rows if t == "orient")
    got = json.loads(answer)
    assert len(answer) < 6000, len(answer)
    assert got["left_out"] == {"handoffs": 3, "older decisions": 194, "open promises": 32}, got["left_out"]   # 6 handoffs, 200 decisions, 40 promises
    assert len(got["handoff"]) == 3 and len(got["recent_decisions"]) == 6 and len(got["open_threads"]) == 8
