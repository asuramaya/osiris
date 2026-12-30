"""A user unit that is stopped while systemd is setting up its credentials (ImportCredential=) can
leave an EMPTY folder behind, $XDG_RUNTIME_DIR/systemd/temporary-credentials/<unit>, that systemd
never clears: every later start then fails with 243/CREDENTIALS "File exists", on any password.

`clear_leftover` removes that one empty folder, only when the unit is stopped, and with `rmdir`
alone: never a recursive removal, and a folder with anything in it is left and said so. One helper
for the password move and for the deploy's restarts."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path


def runtime_dir() -> Path | None:
    value = os.environ.get("XDG_RUNTIME_DIR")
    return Path(value) if value else None


def _candidates(unit: str, runtime: Path) -> list[Path]:
    root = runtime / "systemd" / "temporary-credentials"
    names = [unit] if unit.endswith((".service", ".socket")) else [unit, unit + ".service"]
    return [root / n for n in names]


def clear_leftover(
    unit: str,
    *,
    active: bool,
    runtime: Path | None = None,
    say: Callable[[str], None] | None = None,
) -> bool:
    """True when an empty leftover folder of this unit was removed. Nothing is removed while the
    unit is active (it may be using it), when the path is not a plain directory (a link is never
    followed), or when the folder is not empty (that is said, and left)."""
    base = runtime if runtime is not None else runtime_dir()
    if base is None or active:
        return False
    for path in _candidates(unit, base):
        if path.is_symlink() or not path.is_dir():
            continue
        try:
            os.rmdir(path)  # rmdir only: it refuses a folder that holds anything
        except OSError:
            if say is not None:
                say(f"{path} is a leftover of {unit} that is not empty, so it was left as it is.")
            return False
        if say is not None:
            say(f"{unit}: an empty leftover folder of its credentials was removed ({path}).")
        return True
    return False
