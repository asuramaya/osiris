"""Gates take turns: at most a few test runs at a time on this computer.

Up to five commit gates used to run their whole test selection at once, each slower for the
others, and the slowest were cut off. Now a gate that is ready for its tests takes a free slot, or
waits for one and says every 30 seconds whose turn it is waiting for. A slot is a lock on a file
under ~/.osiris: the system lets go of it when the process holding it dies, so there is never a
stale lock to clear, and a lock file's own text only says who holds it, it is never believed.
After a ceiling the gate runs anyway and says so: a wait must never turn into a refused commit.

The wait is not part of any test's time limit: the turn is taken before the limit is worked out
and before the first test process starts. Nothing here skips a test.
"""
from __future__ import annotations

import fcntl
import json
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

SLOTS = 2
CEILING_SECS = 20 * 60
SAY_EVERY_SECS = 30.0
POLL_SECS = 1.0


class Locker(Protocol):
    """What a slot is: tried, held, released, and able to say who holds it."""

    def try_lock(self, slot: int) -> Any | None: ...
    def release(self, token: Any) -> None: ...
    def write_holder(self, token: Any, text: str) -> None: ...
    def holder(self, slot: int) -> str: ...


class FileLocker:
    """Slots as flock()ed files. The lock belongs to the open file, so it goes when the process
    does, however it dies."""

    def __init__(self, directory: Path) -> None:
        self.dir = directory

    def _path(self, slot: int) -> Path:
        return self.dir / f"slot-{slot}"

    def try_lock(self, slot: int) -> int | None:
        self.dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(self._path(slot), os.O_RDWR | os.O_CREAT | os.O_CLOEXEC, 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            return None
        return fd

    def release(self, token: int) -> None:
        try:
            fcntl.flock(token, fcntl.LOCK_UN)
        finally:
            os.close(token)

    def write_holder(self, token: int, text: str) -> None:
        os.ftruncate(token, 0)
        os.pwrite(token, text.encode(), 0)

    def holder(self, slot: int) -> str:
        try:
            raw = self._path(slot).read_text()
            said = json.loads(raw)
            return f"{said['who']} (since {said['since']})"
        except (OSError, ValueError, KeyError, TypeError):
            return "another gate run"


def _words(secs: float) -> str:
    s = int(round(secs))
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d} s"


class Turn:
    """One gate's place in the queue. `ensure()` blocks until it has a slot (or the ceiling),
    `release()` gives it back; both are safe to call more than once."""

    def __init__(
        self, *, who: str, locker: Locker | None = None, slots: int | None = None,
        ceiling: float | None = None, say: Callable[[str], None] | None = None,
        now: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], str] | None = None,
    ) -> None:
        explicit = locker is not None
        env = os.environ
        self.slots = slots if slots is not None else int(env.get("OSIRIS_GATE_SLOTS", SLOTS))
        self.ceiling = ceiling if ceiling is not None else float(
            env.get("OSIRIS_GATE_QUEUE_CEILING", CEILING_SECS))
        # a gate run from inside a test run (the gate's own tests) never queues behind itself
        self.off = self.slots <= 0 or (not explicit and (
            bool(env.get("OSIRIS_GATE_IN_TURN")) or "PYTEST_CURRENT_TEST" in env))
        self.locker = locker or FileLocker(
            Path(env.get("OSIRIS_GATE_LOCK_DIR") or Path.home() / ".osiris" / "gate-slots"))
        self.who, self.say, self.now, self.sleep = who, say or (lambda t: print(t, flush=True)), \
            now, sleep
        self.clock = clock or (lambda: time.strftime("%H:%M:%S"))
        self.token: Any | None = None
        self.waited: float | None = None       # seconds spent waiting, None when it never queued
        self.ran_anyway = False

    def _holders(self) -> str:
        return "; ".join(self.locker.holder(i) for i in range(self.slots))

    def ensure(self) -> None:
        if self.off or self.token is not None or self.ran_anyway or self.waited is not None:
            return
        start = self.now()
        next_say = start + SAY_EVERY_SECS
        while True:
            for i in range(self.slots):
                token = self.locker.try_lock(i)
                if token is not None:
                    self.token = token
                    self.waited = self.now() - start
                    self.locker.write_holder(token, json.dumps(
                        {"who": self.who, "since": self.clock(), "pid": os.getpid()}))
                    if self.waited >= 1:
                        self.say(f"gate_hook: my turn, after waiting {_words(self.waited)}")
                    return
            t = self.now()
            if t - start >= self.ceiling:
                self.waited, self.ran_anyway = t - start, True
                self.say(f"gate_hook: waited {_words(t - start)} for a turn and the ceiling of "
                         f"{_words(self.ceiling)} is reached: running anyway, while "
                         f"{self._holders()} still run")
                return
            if t >= next_say:
                self.say(f"gate_hook: waiting for a turn, at most {self.slots} test runs at a "
                         f"time; waited {_words(t - start)} so far, waiting for: "
                         f"{self._holders()}")
                next_say = t + SAY_EVERY_SECS
            self.sleep(POLL_SECS)

    def release(self) -> None:
        if self.token is not None:
            token, self.token = self.token, None
            self.locker.release(token)

    def line(self) -> str | None:
        """The closing line about the wait, or None when there was nothing to say."""
        if self.waited is None or (self.waited < 1 and not self.ran_anyway):
            return None
        how = " (the ceiling was reached and it ran anyway)" if self.ran_anyway else ""
        return (f"gate_hook: waited {_words(self.waited)} for a turn (at most {self.slots} "
                f"test runs at a time){how}")
