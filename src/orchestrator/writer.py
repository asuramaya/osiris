"""Which program and model is writing right now, kept beside the entry it writes.

An entry already carries the agent that wrote it. The program (Claude Code, Crush, any other)
and the model used to hang off the agent's own record alone, which a session that has only
just arrived does not have, and which a later session can change. The memory server sets this
once it knows who is calling; the capture functions read it. Unset (the daemons, the command
line, a test) nothing extra is recorded."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime

from src.actions.core import Actions

HARNESS = "written_harness"
MODEL = "written_model"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Writer:
    agent_id: str
    harness: str | None
    model: str | None = None
    # asked at the moment of writing, when the caller's model can change while it is connected
    look: Callable[[], Awaitable[str | None]] | None = None


current_writer: ContextVar[Writer | None] = ContextVar("osiris_current_writer", default=None)


async def stamp_writer(
    a: Actions, obj: uuid.UUID, *, source: str, observed: datetime, confidence: float,
    evidence_class: str,
) -> None:
    """Record the program and model on an entry being written for the FIRST time: call it before
    the entry's summary is asserted. Someone restating an entry never takes the credit, and a
    write made in another agent's name carries nothing rather than the wrong program."""
    who = current_writer.get()
    if who is None or who.agent_id != source:
        return
    if await a.pool.fetchval(
            "SELECT 1 FROM assertions WHERE object_id=$1 AND name='summary' LIMIT 1", obj):
        return
    model = await who.look() if who.look is not None else who.model
    # said out loud: a missing model would be read off the agent's own, older record
    for name, value in ((HARNESS, who.harness), (MODEL, model or UNKNOWN)):
        if value:
            await a.assert_property(obj, name, value, source, observed, confidence,
                                    evidence_class=evidence_class)
