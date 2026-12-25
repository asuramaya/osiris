"""A plain warning before the disk is full.

A full disk stops everything, reads too (Postgres has to write to answer), and nothing tells the
person beforehand. This says so once the free space is under the smaller of 2 GB and 5 % of the
disk. Which disk: the one the database lives on, i.e. the folder Docker reports as its own
(`docker info`), asked once an hour and with a short time limit; where that cannot be read (no
Docker answer, or a folder this computer cannot see, as with Docker Desktop's disk image on a Mac)
the disk the disk brake reads (the root), and the words say which one. Where no number can be read
there is no warning, never a guess."""
from __future__ import annotations

import os
import shutil
import subprocess
import time

GB = 1024 ** 3
FREE_BELOW_GB = 2.0
FREE_BELOW_FRACTION = 0.05
ASK_EVERY_SECS = 3600.0
ASK_LIMIT_SECS = 3.0

_asked: tuple[float, str | None] = (-1e12, None)


def warning(free: int, total: int, where: str | None = None) -> str | None:
    if total <= 0 or free < 0:
        return None
    if free >= min(FREE_BELOW_GB * GB, FREE_BELOW_FRACTION * total):
        return None
    left = f"{free / GB:.1f} GB" if free >= GB / 10 else f"{free / (1024 ** 2):.0f} MB"
    which = (f"The disk that holds Docker's data ({where})" if where
             else "The disk this computer runs from")
    return (f"{which} is nearly full: {left} free of {total / GB:.0f} GB. When it is full nothing "
            "can be saved or read. Free some space; `docker system df` shows what Docker's data "
            "takes.")


def docker_root(now: float | None = None) -> str | None:
    """The folder Docker keeps its data in, as Docker says it, or None (not asked more than once
    an hour; a hang or a failure is answered with None and also remembered for the hour)."""
    global _asked
    t = time.monotonic() if now is None else now
    if t - _asked[0] < ASK_EVERY_SECS:
        return _asked[1]
    found: str | None = None
    try:
        got = subprocess.run(["docker", "info", "--format", "{{.DockerRootDir}}"],
                             capture_output=True, text=True, timeout=ASK_LIMIT_SECS)
        text = got.stdout.strip()
        if got.returncode == 0 and text.startswith("/"):
            found = text
    except (OSError, subprocess.SubprocessError):
        found = None
    _asked = (t, found)
    return found


def current() -> str | None:
    """The warning for this computer now, or None (enough room, or no number can be read)."""
    try:
        root = docker_root()
        if root and os.path.isdir(root):
            usage = shutil.disk_usage(root)
            return warning(usage.free, usage.total, root)
    except OSError:
        pass                                            # a folder we cannot see: the root below
    try:
        from src.orchestrator.disk_brake import disk_usage

        free, total = disk_usage()
    except Exception:  # noqa: BLE001 - no number, no warning
        return None
    return warning(free, total)
