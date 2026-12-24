"""One plain sentence for why two records may be the same, for the possible-duplicates list.

The stored reasons are written for the fold tools: session names, folder paths and rule names.
This turns the agent kinds into words a person can judge from, and passes anything else through."""
from __future__ import annotations

from typing import Any

_AGENT = {
    "view-alias": "It has no conversation of its own. It looks like another view of the same "
                  "session as the other one.",
    "charter-match": "Nobody else is recorded in its folder and the project has one agent, "
                     "so it is probably that agent seen twice.",
}


def plain_reason(reasons: dict[str, Any], score: float) -> str:
    """The sentence shown under a pair. `reasons` is the stored dict, `score` the match score."""
    kind, cls = reasons.get("kind"), reasons.get("class")
    if kind == "agent-fold":
        if cls == "restart-mint":
            return ("It started in the folder of an agent that is the project's only one, so it is "
                    "probably that agent started again." if score >= 0.7 else
                    "It started in the folder of a named agent, but other agents share the "
                    "project, so check by hand.")
        if cls == "charter-match" and score < 0.7:
            return ("The project has several agents, so it is not clear which one this is. "
                    "Check by hand.")
        if cls in _AGENT:
            return _AGENT[str(cls)]
        return "These look like two records of one agent."
    signals = reasons.get("signals")
    if isinstance(signals, list) and signals:
        return ". ".join(str(s) for s in signals[:2])
    return ""
