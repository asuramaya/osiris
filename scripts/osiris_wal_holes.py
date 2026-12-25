"""Is every archived WAL segment since the newest base backup there and not empty?

    python scripts/osiris_wal_holes.py [VAULT]

Point-in-time recovery replays segments in order and stops at the first it cannot read, so one
missing or empty segment ends every restore there, silently, until the next base backup. Prints
the holes and exits 10 when there are any (osiris_backup.sh then takes a new base backup, which
starts a new unbroken run, and tells the operator's desk). Reads names and sizes only.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scripts.osiris_prune_ladder import (  # noqa: E402
    _WAL_SEGMENT_RE,
    _backup_start_segment,
    _scan,
    _segment_key,
)

SEGMENTS_PER_LOG = 256  # 16 MB segments


def _position(name: str) -> tuple[int, int]:
    tl, log, no = _segment_key(name)
    return tl, log * SEGMENTS_PER_LOG + no


def holes(wal_dir: Path, start: str) -> list[str]:
    """One line for each segment at or after `start` that is empty or missing, up to the newest
    one here. The segments behind the newest may simply not have been pulled yet."""
    sizes: dict[tuple[int, int], int] = {}
    if wal_dir.is_dir():
        for p in wal_dir.iterdir():
            if m := _WAL_SEGMENT_RE.match(p.name):
                at = _position(m.group(1))
                sizes[at] = max(sizes.get(at, 0), p.stat().st_size)
    tl, first = _position(start)
    here = [n for t, n in sizes if t == tl and n >= first]
    out = []
    for n in range(first, max(here, default=first - 1) + 1):
        size = sizes.get((tl, n))
        if not size:
            name = f"{tl:08X}{n // SEGMENTS_PER_LOG:08X}{n % SEGMENTS_PER_LOG:08X}"
            out.append(f"{name} is {'missing' if size is None else 'empty'}")
    return out


def check(vault: Path) -> list[str]:
    """The holes since the newest base backup; none when there is no base backup to start from."""
    bases = _scan(vault / "basebackups")
    if not bases:
        return []
    newest = max(bases, key=lambda f: f.when).path
    start = _backup_start_segment(newest)
    if start is None:
        return [f"{Path(newest).name} does not say where its replay starts"]
    return holes(vault / "wal_archive", start)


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
