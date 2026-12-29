"""Is an agent's memory being condensed right now, since when, and who asked for it?

The program that runs the agent says nowhere that it condenses: the session's list keeps the word
it had before. The hook it calls just before (scripts/osiris_hook.py, `precompact`) leaves one
small record for the session. The record ends with what comes after the condensing: the session
starting again (the hook takes the record away), or, in the conversation's own file from the place
where it ended then, the line that marks the boundary, a command's answer (it was called off or
failed), or words of the agent that are newer (it goes on working, so nothing holds it up). At
the latest it ends after LIMIT."""
from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

FOLDER_ENV = "OSIRIS_CONDENSING_DIR"
_DEFAULT = "~/.local/state/osiris/condensing"
LIMIT = timedelta(minutes=15)
_READ = 4 * 1024 * 1024     # of what was written since, at most
_SAME = timedelta(seconds=2)    # an answer still on its way to the file when the hook ran
_NAME = re.compile(r"[0-9A-Za-z-]{8,64}")
BY = ("osiris", "you", "itself")


def folder() -> Path:
    return Path(os.environ.get(FOLDER_ENV) or _DEFAULT).expanduser()


def _time(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _over(record: dict[str, Any], since: datetime) -> bool:
    """Does the conversation's file say that it ended?"""
    try:
        path, begin = Path(str(record["transcript"])), int(record["size"])
        with path.open("rb") as f:
            f.seek(begin)
            text = f.read(_READ)
    except (KeyError, ValueError, TypeError, OSError):
        return False
    for line in text.split(b"\n"):
        if b'"compact_boundary"' in line or b"<local-command-std" in line:
            kind = "end"
        elif b'"assistant"' in line:
            kind = "said"
        else:
            continue
        try:
            got = json.loads(line)
        except ValueError:      # the line is still being written
            continue
        at = _time(got.get("timestamp"))
        if kind == "end" and got.get("type") in ("system", "user") \
                and (at is None or at >= since):
            return True
        if got.get("type") == "assistant" and at is not None and at > since + _SAME:
            return True
    return False


def now(job: dict[str, Any], at: datetime | None = None) -> dict[str, Any] | None:
    """`{since, by, at}` while the memory of this session (its state record, or its row in the
    list) is condensed, else None. `by` is "osiris", "you" or "itself"; `at` is the fullness in
    percent Osiris named, or None."""
    session = str(job.get("sessionId") or "")
    if not _NAME.fullmatch(session):
        return None
    try:
        record = json.loads((folder() / f"{session}.json").read_text())
    except (OSError, ValueError):
        return None
    since = _time(record.get("since")) if isinstance(record, dict) else None
    if since is None or (at or datetime.now(UTC)) - since > LIMIT or _over(record, since):
        return None
    by, full = record.get("by"), record.get("at")
    return {"since": since.isoformat(), "by": by if by in BY else "itself",
            "at": full if isinstance(full, int) else None}
