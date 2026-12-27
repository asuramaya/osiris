"""Starting a small program without holding up the server.

uvloop starts a program by copying the whole process first. For a console that holds half a
gigabyte that takes 25 to 40 ms, and nobody gets an answer in that time. So the console is run on
Python's own loop (`--loop asyncio` wherever it is started), which makes no copy. Started from a
thread there is none on either loop, and the loop is held for less than a millisecond. For what is
asked again and again (the list of agents, the state of the services)."""
from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Mapping

LONGEST = 120.0   # seconds: no thread waits longer for a program, whatever its caller forgot


class Started:
    """A running program, with the few things of asyncio's own that its callers use."""

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        self._proc = proc

    @property
    def returncode(self) -> int | None:
        return self._proc.returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        return await self.read(LONGEST)

    async def read(self, limit: float) -> tuple[bytes, bytes]:
        """What it prints, to its end. After `limit` seconds it is ended: TimeoutError."""
        return await asyncio.to_thread(self._read, limit)

    def _read(self, limit: float) -> tuple[bytes, bytes]:
        try:
            out, err = self._proc.communicate(timeout=limit)
        except subprocess.TimeoutExpired as exc:
            self._proc.kill()
            self._proc.wait(timeout=5)
            raise TimeoutError(f"{self._proc.args!r} took longer than {limit:g} s") from exc
        return out or b"", err or b""

    async def wait(self) -> int:
        return await asyncio.to_thread(self._proc.wait, LONGEST)

    def kill(self) -> None:
        self._proc.kill()


def _end_if_started(task: asyncio.Task[subprocess.Popen[bytes]]) -> None:
    if not task.cancelled() and task.exception() is None:
        task.result().kill()


async def start(
    *argv: str, env: Mapping[str, str] | None = None, complaints: bool = False,
) -> Started:
    """Start `argv`; what it prints is kept. Its complaints are dropped, or with `complaints` go
    where the server's own go. OSError when it is missing."""
    def go() -> subprocess.Popen[bytes]:
        return subprocess.Popen(  # noqa: S603 - fixed words from the callers, never a shell
            argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=None if complaints else subprocess.DEVNULL, env=env)

    task = asyncio.create_task(asyncio.to_thread(go))
    try:
        return Started(await asyncio.shield(task))
    except asyncio.CancelledError:
        task.add_done_callback(_end_if_started)     # nobody is left to end it later
        raise


async def printed(*argv: str, limit: float) -> bytes:
    """What `argv` prints. TimeoutError when it takes longer than `limit` seconds; it is then
    ended, as it is when the one who asked goes away."""
    proc = await start(*argv)
    try:
        out, _ = await proc.read(limit)
    except asyncio.CancelledError:
        proc.kill()
        raise
    return out
