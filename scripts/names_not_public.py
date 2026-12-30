"""Write the list of names and ids that must not be in what is published, outside the repository.

    DATABASE_URL=<the running system's database> uv run python scripts/names_not_public.py [FILE]
                                                    (default file ~/.osiris/names-not-public.txt)

It reads the running system (the seats' names, the agents' short ids, the projects' names) and
writes one entry a line. A name that is also an ordinary word is left out by a file beside it:
the same name with ".ignore" added, one entry a line. tests/test_no_names_in_what_is_added.py
reads both and fails on any added line that holds one of the entries; where the file does not exist
(GitHub, a fresh clone) the test skips. Nothing in it is written to the graph."""
from __future__ import annotations

import asyncio
import os
import re
import sys
from pathlib import Path

DEFAULT = Path.home() / ".osiris" / "names-not-public.txt"
_PLACEHOLDER = re.compile(r"dead|beef|cafe|abcd|1234|0000|ffff", re.I)   # ids that look made up


async def _read() -> list[str]:
    import asyncpg
    from src.config.dev_env import prefer_install_env

    prefer_install_env()    # an old exported address has the password from before
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        raise SystemExit("Say which database to read: DATABASE_URL=<its address> (read only).")
    conn = await asyncpg.connect(dsn, timeout=5,
                                 server_settings={"default_transaction_read_only": "on"})
    try:
        out: set[str] = set()
        for r in await conn.fetch(
                "SELECT a.value #>> '{}' AS v FROM current_assertions a JOIN objects o ON "
                "o.id = a.object_id WHERE o.type IN ('Seat', 'Agent') AND a.name IN "
                "('handle', 'name', 'display_name')"):
            first = str(r["v"] or "").split(" ")[0]
            if re.fullmatch(r"[A-Za-z]{3,}", first):
                out.add(first)
        for r in await conn.fetch("SELECT canonical FROM objects WHERE type = 'Agent'"):
            m = re.match(r"agent:(?:seat-)?([0-9a-f]{8})", r["canonical"])
            if m and not _PLACEHOLDER.search(m.group(1)):
                out.add(m.group(1))
        for r in await conn.fetch(
                "SELECT canonical FROM objects WHERE type = 'SoftwareProject' "
                "AND status = 'active'"):
            name = r["canonical"].removeprefix("repo:")
            if re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{4,}", name) :
                out.add(name)
        return sorted(out)
    finally:
        await conn.close()


def main(argv: list[str]) -> int:
    path = Path(argv[1]) if len(argv) > 1 else DEFAULT
    names = asyncio.run(_read())
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(names) + "\n")
    path.chmod(0o600)
    print(f"{len(names)} entries written to {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
