"""A plain warning before the disk is full.

A full disk stops everything, reads too (Postgres has to write to answer), and nothing tells the
person beforehand. This says so once the free space is under the smaller of 2 GB and 5 % of the
disk, using the number the disk brake already reads (disk_brake.disk_usage). Where that number
cannot be read there is no warning, never a guess."""
from __future__ import annotations

GB = 1024 ** 3
FREE_BELOW_GB = 2.0
FREE_BELOW_FRACTION = 0.05


def warning(free: int, total: int) -> str | None:
    if total <= 0 or free < 0:
        return None
    if free >= min(FREE_BELOW_GB * GB, FREE_BELOW_FRACTION * total):
        return None
    left = f"{free / GB:.1f} GB" if free >= GB / 10 else f"{free / (1024 ** 2):.0f} MB"
    return (f"The disk is nearly full: {left} free of {total / GB:.0f} GB. When it is full nothing "
            "can be saved or read. Free some space; `docker system df` shows what Docker's data "
            "takes.")


def current() -> str | None:
    """The warning for this computer now, or None (enough room, or the number cannot be read)."""
    try:
        from src.orchestrator.disk_brake import disk_usage

        free, total = disk_usage()
    except Exception:  # noqa: BLE001 - no number, no warning
        return None
    return warning(free, total)
