"""The Map's picture, built in a process of its own.

A build reads every object and every link and takes ten seconds and more of calculation. In the
console's own process that held up everybody's answers for seconds in all, in pieces of up to 0.4 s,
even from a thread: Python runs one thread at a time. Here it shares nothing with the server but
the database, and its memory is gone when it ends.

`build_apart(pool)` stands in for `graph_stream.fetch_snapshot(pool)` and gives the same bytes. The
address of the database goes to the new process through its environment, never its command line."""
from __future__ import annotations

import asyncio
import contextlib
import os
import sys
from pathlib import Path

import asyncpg

from src.missing import MissingPackage
from src.orchestrator import programs

LIMIT = 300.0           # seconds; a build that takes longer is ended and tried again next round
_ADDRESS = "OSIRIS_GRAPH_BUILD_DATABASE"
_NO_PACKAGE = 3         # the exit code for "this install lacks a package": its sentence is printed
_ROOT = Path(__file__).resolve().parents[2]


async def build_apart(pool: asyncpg.Pool) -> bytes:
    from src.orchestrator.graph_stream import fetch_snapshot

    address = (getattr(pool, "_osiris_side_connect", None) or (None,))[0]
    if not address:
        return await fetch_snapshot(pool)
    path = os.pathsep.join(p for p in (str(_ROOT), os.environ.get("PYTHONPATH", "")) if p)
    proc = await programs.start(
        sys.executable, "-m", "src.orchestrator.graph_build",
        env={**os.environ, _ADDRESS: str(address), "PYTHONPATH": path}, complaints=True)
    try:
        out, _ = await proc.read(LIMIT)
    except asyncio.CancelledError:
        proc.kill()
        raise
    if proc.returncode == _NO_PACKAGE:
        raise MissingPackage(out.decode(errors="replace").strip())
    if proc.returncode != 0 or len(out) < 4:
        raise RuntimeError(f"the Map's build ended with code {proc.returncode}")
    return out


async def _build(address: str) -> bytes:
    from src.db.pool import create_pool
    from src.orchestrator.graph_stream import fetch_snapshot

    pool = await create_pool(address, max_size=3, application_name="osiris-console-map")
    try:
        return await fetch_snapshot(pool)
    finally:
        await pool.close()


def main() -> int:
    with contextlib.suppress(OSError):
        os.nice(5)      # the pages come first on a busy computer
    try:
        out = asyncio.run(_build(os.environ[_ADDRESS]))
    except MissingPackage as exc:
        out, code = str(exc).encode(), _NO_PACKAGE
    else:
        code = 0
    sys.stdout.buffer.write(out)
    sys.stdout.buffer.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
