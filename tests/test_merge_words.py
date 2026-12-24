"""The possible-duplicates reason, said plainly for agents."""
from __future__ import annotations

from src.api.merge_words import plain_reason


def test_agent_reasons_carry_no_session_names_or_paths() -> None:
    raw = ["no transcript for sid 2618cd42 anywhere under /home/x/.claude/projects",
           "co-resident at /home/x/code with agent:667ed448-ii"]
    for cls, score in (("view-alias", 0.9), ("restart-mint", 0.75), ("restart-mint", 0.55),
                       ("charter-match", 0.75), ("charter-match", 0.55)):
        said = plain_reason({"kind": "agent-fold", "class": cls, "signals": raw}, score)
        assert said and "/home" not in said and "sid" not in said and "agent:" not in said
    assert "check by hand" in plain_reason({"kind": "agent-fold", "class": "restart-mint"}, 0.55)


def test_other_pairs_keep_their_own_signals() -> None:
    assert plain_reason({"signals": ["github handle matches identity: ada"]}, 0.9) == (
        "github handle matches identity: ada")
    assert plain_reason({}, 0.5) == ""
