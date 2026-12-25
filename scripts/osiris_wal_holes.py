"""Is every archived WAL segment since the newest base backup there and whole?

    python scripts/osiris_wal_holes.py [VAULT]

Point-in-time recovery replays segments in order and stops at the first it cannot read, so one
missing or empty segment ends every restore there, silently, until the next base backup. Prints
the holes and exits 10 when there are any (osiris_backup.sh then takes a new base backup, which
starts a new unbroken run, and tells the operator's desk). A compressed segment is tested with
zstd where that is installed, a plain one by its size.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.osiris_prune_ladder import (  # noqa: E402
    _WAL_SEGMENT_RE,
    _backup_start_segment,
    _scan,
    _segment_key,
)

SEGMENT_BYTES = 16 * 1024 * 1024
SEGMENTS_PER_LOG = 256  # of that size


def _position(name: str) -> tuple[int, int]:
    tl, log, no = _segment_key(name)
    return tl, log * SEGMENTS_PER_LOG + no


def _segments(wal_dir: Path) -> dict[tuple[int, int], Path]:
    """The largest file of each segment here (a segment may lie here plain and compressed)."""
    found: dict[tuple[int, int], Path] = {}
    for p in wal_dir.iterdir() if wal_dir.is_dir() else ():
        if m := _WAL_SEGMENT_RE.match(p.name):
            at = _position(m.group(1))
            if at not in found or p.stat().st_size > found[at].stat().st_size:
                found[at] = p
    return found


def holes(wal_dir: Path, start: str) -> list[str]:
    """One line for each segment at or after `start` that is empty or missing, up to the newest
    one here. The segments behind the newest may simply not have been pulled yet. A later
    timeline (the database was restored and went on) begins where the one before it was left, so
    it must join on without a gap."""
    here = _segments(wal_dir)
    tl, first = _position(start)
    last = first - 1  # the newest segment the unbroken run has reached so far
    out = []
    for line in sorted({t for t, _ in here if t >= tl}):
        mine = [n for t, n in here if t == line and n >= first]
        if not mine:
            continue
        begin = first if line == tl else min(min(mine), last + 1)
        for n in range(begin, max(mine) + 1):
            at = here.get((line, n))
            if at is None or not at.stat().st_size:
                name = f"{line:08X}{n // SEGMENTS_PER_LOG:08X}{n % SEGMENTS_PER_LOG:08X}"
                out.append(f"{name} is {'missing' if at is None else 'empty'}")
        last = max(last, max(mine))
    return out


def cut(wal_dir: Path, start: str) -> list[str]:
    """One line for each segment at or after `start` that is there but not whole."""
    tl, first = _position(start)
    files = [p for (t, n), p in sorted(_segments(wal_dir).items())
             if t >= tl and n >= first and p.stat().st_size]
    bad = [p for p in files if p.suffix != ".zst" and p.stat().st_size != SEGMENT_BYTES]
    packed = [p for p in files if p.suffix == ".zst"]
    if shutil.which("zstd"):
        for i in range(0, len(packed), 200):  # together is fast; one by one only to name it
            part = packed[i:i + 200]
            if not _whole(part):
                bad += [p for p in part if not _whole([p])]
    return [f"{p.name} is cut short or damaged" for p in bad]


def _whole(files: list[Path]) -> bool:
    return subprocess.run(["zstd", "-tq", "--", *map(str, files)], capture_output=True,
                          timeout=600).returncode == 0


def check(vault: Path) -> list[str]:
    """The holes since the newest base backup; none when nothing was ever archived."""
    bases = _scan(vault / "basebackups")
    if not bases:
        return (["there is no base backup, so the archived segments cannot be used"]
                if _segments(vault / "wal_archive") else [])
    newest = max(bases, key=lambda f: f.when).path
    start = _backup_start_segment(newest)
    if start is None:
        return [f"{Path(newest).name} does not say where its replay starts"]
    return holes(vault / "wal_archive", start) + cut(vault / "wal_archive", start)


def main() -> int:
    vault = Path(sys.argv[1] if len(sys.argv) > 1
                 else os.environ.get("OSIRIS_VAULT") or Path.home() / "osiris-vault")
    found = check(vault)
    for line in found[:10]:
        print(line)
    if len(found) > 10:
        print(f"and {len(found) - 10} more")
    return 10 if found else 0


if __name__ == "__main__":
    sys.exit(main())
