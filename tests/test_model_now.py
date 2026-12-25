"""The model on an entry is the one running when it was written, or unknown."""
from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from src.ingest.harness import SessionLocator
from src.orchestrator import model_now as mod

OPENED = datetime(2026, 1, 5, 12, tzinfo=UTC)


def _turn(model: str, secs: int, **more: Any) -> dict[str, Any]:
    return {"type": "assistant", "timestamp": (OPENED + timedelta(seconds=secs)).isoformat(),
            "message": {"model": model}, **more}


_SWITCH = {"type": "user", "message": {"content": "<command-name>/model</command-name>"}}


@pytest.mark.parametrize(("rows", "said"), [
    ([_turn("a", 1)], "a"),
    ([_turn("a", 1), _turn("b", 2)], "b"),                       # switched: the newer turn
    ([_turn("a", 1), _SWITCH], None),                            # asked for, no turn since
    ([_turn("a", 1), _SWITCH, _turn("b", 2)], "b"),
    ([_turn("a", -60)], None),                                   # an earlier run of the session
    ([_turn("a", -60), _turn("b", 1)], "b"),
    ([_turn("a", 1), _turn("small", 2, isSidechain=True)], "a"),  # a helper's turn is not ours
    ([_turn("a", 1), _turn("<synthetic>", 2)], "a"),
    ([], None),
])
async def test_only_a_turn_of_this_run_names_the_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, Any]], said: str | None,
) -> None:
    path = tmp_path / "abcdef12.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    at = SessionLocator(anchor_sid="abcdef12", session_id="abcdef12", harness="claude-code",
                        source_path=str(path), cwd=None, project=None)
    monkeypatch.setattr(mod, "_found", {"/j/jobs/abcdef12": at})
    assert await mod.model_now("/j/jobs/abcdef12", None, connected=OPENED) == said
    assert await mod.model_now("/j/jobs/abcdef12", None, connected=None) is None
    assert await mod.model_now(None, None, connected=OPENED) is None
