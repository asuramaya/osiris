"""Reading conversations through in a process of its own.

Who wrote a commit is read out of the transcripts, and after a start all of it is read again:
gigabytes of text. In a thread of the console that took most of one processor for more than a
minute, and Python runs one thread at a time, so every page waited beside it, up to half a second.
Nobody waits for these answers. Here they are read behind everybody, and the memory is gone when
the process ends.

One line in, one line out. The process has no database and ends with its last question: when its
input is closed, also because the console itself is gone. Where it cannot be started, or fails,
the reading is done in a thread as before."""
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

_log = logging.getLogger(__name__)

LIMIT = 120.0           # seconds for one file
_ROOT = Path(__file__).resolve().parents[2]
_MODULE = "src.ingest.reader_apart"


class Apart:
    """The reader for one piece of work: started with its first question, ended by `close`."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen[bytes] | None = None
        self._failed = False

    async def ask(self, name: str, given: list[Any], instead: Callable[[], Any]) -> Any:
        """What `name` answers for `given`; `instead` gives the same answer in this process."""
        if not self._failed:
            try:
                return await asyncio.wait_for(asyncio.to_thread(self._ask, name, given), LIMIT)
            except (OSError, ValueError, TimeoutError):
                _log.warning("the reader apart gave no answer, read in a thread", exc_info=True)
                self._failed = True
                self._end()
        return await asyncio.to_thread(instead)

    def _ask(self, name: str, given: list[Any]) -> Any:
        if self._proc is None:
            path = os.pathsep.join(p for p in (str(_ROOT), os.environ.get("PYTHONPATH", "")) if p)
            self._proc = subprocess.Popen(  # noqa: S603 - our own words, never a shell
                [sys.executable, "-m", _MODULE], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                env={**os.environ, "PYTHONPATH": path})
        proc = self._proc
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(json.dumps([name, given]).encode() + b"\n")
        proc.stdin.flush()
        return json.loads(proc.stdout.readline())      # an ended process answers with nothing

    def _end(self) -> None:
        proc, self._proc = self._proc, None
        if proc is not None:
            proc.kill()             # it only reads: there is nothing to finish
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
            for pipe in (proc.stdin, proc.stdout):
                if pipe is not None:
                    with contextlib.suppress(OSError):
                        pipe.close()

    def close(self) -> None:
        self._end()
        self._failed = False        # the next piece of work tries it again


def main() -> int:
    from src.ingest.commit_writers import ANSWERS

    with contextlib.suppress(OSError):
        os.nice(10)         # everybody else comes first
    for line in sys.stdin.buffer:
        name, given = json.loads(line)
        sys.stdout.buffer.write(json.dumps(ANSWERS[name](*given)).encode() + b"\n")
        sys.stdout.buffer.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
