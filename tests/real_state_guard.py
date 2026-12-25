"""No test may write this machine's own Osiris state: the records under `~/.local/state/osiris`
and the settings and sealed keys under `~/.config`.

The suite points every known file at scratch (`_no_real_home_state` in conftest.py). A list of
files is only as good as the last person who added to it, and code that saves a record usually
swallows a failed save, so a file nobody listed was written for weeks without a sign: a test's
made-up key stood in the live record as proved. This watches the writes themselves. Python
announces each file it opens, renames or removes (`sys.addaudithook`); a write inside a watched
folder is refused before it happens and noted, and the fixture fails the test that did it even
when the code under test swallowed the refusal.

It sees this process only. A program a test starts is covered by the redirected environment it
inherits, not by this."""
from __future__ import annotations

import os
import pwd
import sys
from pathlib import Path
from typing import Any

_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
# the event, and how many of its first arguments are paths it changes
_CHANGES = {"os.rename": 2, "os.remove": 1, "os.mkdir": 1, "os.rmdir": 1, "os.truncate": 1,
            "os.chmod": 1, "os.link": 2, "os.symlink": 2}


def real_state_dirs() -> tuple[Path, ...]:
    """From the password database, not `$HOME`, which a test may have changed."""
    home = Path(pwd.getpwuid(os.getuid()).pw_dir)
    return (home / ".local" / "state" / "osiris", home / ".config" / "osiris",
            home / ".config" / "credstore.encrypted")


class Guard:
    def __init__(self) -> None:
        self.roots: tuple[str, ...] = tuple(str(p) for p in real_state_dirs())
        self.seen: list[str] = []

    def take(self) -> list[str]:
        """What was refused since the last call."""
        seen, self.seen = self.seen, []
        return seen

    def _inside(self, path: Any) -> bool:
        if not isinstance(path, (str, bytes, os.PathLike)):
            return False
        text = os.path.abspath(os.fsdecode(path))
        return any(text == r or text.startswith(r + os.sep) for r in self.roots)

    def __call__(self, event: str, args: tuple[Any, ...]) -> None:
        if event == "open":
            path, _mode, flags = args
            changed = (path,) if isinstance(flags, int) and flags & _WRITE_FLAGS else ()
        elif event in _CHANGES:
            changed = args[:_CHANGES[event]]
        else:
            return
        for path in changed:
            if self._inside(path):
                self.seen.append(
                    f"{event} {os.fsdecode(path)} ({os.environ.get('PYTEST_CURRENT_TEST', '?')})")
                raise PermissionError(f"a test may not change this machine's own state: {path!r}")


GUARD = Guard()
_installed = False


def install() -> None:
    """Once per process: an audit hook cannot be taken out again."""
    global _installed
    if not _installed:
        sys.addaudithook(GUARD)
        _installed = True
