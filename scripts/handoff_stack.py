"""A throwaway memory server for trying agent programs against: its own Postgres, Redis and
home folder on free ports, gone when the block ends.

Nothing here can reach the real graph: every child process gets a hand-built environment
(never a copy of this one), and the database address is the container's own.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@dataclass
class Stack:
    work: Path
    dsn: str
    redis_url: str
    port: int
    procs: list[subprocess.Popen[bytes]] = field(default_factory=list)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/mcp"

    @property
    def home(self) -> Path:
        return self.work / "home"

    def env(self, **extra: str) -> dict[str, str]:
        """The whole environment of a child: nothing is inherited but the search path."""
        return {"HOME": str(self.home), "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "LANG": "C.UTF-8", **extra}


def _wait_port(port: int, proc: subprocess.Popen[bytes], log: Path, secs: float = 60) -> None:
    end = time.monotonic() + secs
    while time.monotonic() < end:
        if proc.poll() is not None:
            break
        with socket.socket() as s:
            s.settimeout(0.5)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                return
        time.sleep(0.2)
    raise RuntimeError(f"the memory server did not start; its log:\n{log.read_text()[-3000:]}")


@contextlib.contextmanager
def throwaway_stack(keep_files: bool = False, **server_env: str) -> Iterator[Stack]:
    """`server_env` is added to the memory server's own environment (OSIRIS_MCP_PROFILE=core)."""
    from cryptography.fernet import Fernet
    from tests.host_containers import free_port, start_postgres, start_redis

    work = Path(tempfile.mkdtemp(prefix="osiris-handoff-", dir=os.environ.get("TMPDIR")))
    pg = redis = None
    stack: Stack | None = None
    try:
        pg = start_postgres()
        redis = start_redis(1)
        dsn = pg.get_connection_url().replace("postgresql+psycopg2://", "postgresql://")
        redis_url = f"redis://127.0.0.1:{redis.get_exposed_port(6379)}/0"
        stack = Stack(work, dsn, redis_url, free_port())
        stack.home.mkdir()
        env = stack.env(
            DATABASE_URL=dsn, REDIS_URL=redis_url, OSIRIS_MCP_TRANSPORT="streamable-http",
            OSIRIS_MCP_PORT=str(stack.port), OSIRIS_EMBED_PROVIDER="none",
            OSIRIS_EXTRACT_PROVIDER="none", OSIRIS_SOUL_KEY=Fernet.generate_key().decode(),
            **server_env)
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=ROOT, env=env,
                       check=True, capture_output=True)
        # the step every real install runs once: the saved views
        subprocess.run([sys.executable, "-m", "src.cli", "seed", "--compositions-only"],
                       cwd=ROOT, env=env, check=True, capture_output=True)
        log = work / "server.log"
        with log.open("wb") as out:
            proc = subprocess.Popen([sys.executable, "-m", "src.mcp_server"], cwd=ROOT, env=env,
                                    stdout=out, stderr=subprocess.STDOUT)
        stack.procs.append(proc)
        _wait_port(stack.port, proc, log)
        yield stack
    finally:
        for proc in (stack.procs if stack else []):
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        for box in (redis, pg):
            if box is not None:
                box.stop()
        if not keep_files:
            shutil.rmtree(work, ignore_errors=True)
