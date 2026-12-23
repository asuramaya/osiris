#!/usr/bin/env python3
"""A console preview from THIS checkout, on its own port, on a read-only database connection.

    uv run python scripts/preview_readonly.py 8861      # then: check_map_clicks.py --url http://127.0.0.1:8861

The session is opened read-only (`default_transaction_read_only`), so nothing it does can write
the graph; the two writes the console makes at start-up (the type catalog, the trigger
projection) are skipped. Refuses :8011, the live console."""
from __future__ import annotations

import os
import sys

import uvicorn

os.environ.setdefault("DATABASE_URL", "postgresql://osiris:osiris@127.0.0.1:5601/osiris")
os.environ.setdefault("REDIS_URL", "redis://127.0.0.1:6396/0")


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8861
    if port == 8011:
        print("refusing :8011, the live console", file=sys.stderr)
        return 2
    dsn = os.environ["DATABASE_URL"]
    if "default_transaction_read_only" not in dsn:
        sep = "&" if "?" in dsn else "?"
        os.environ["DATABASE_URL"] = (
            dsn + sep + "application_name=preview&options=-c%20default_transaction_read_only%3Don")
    import src.api.app as app_mod

    async def _skip(*_a: object, **_k: object) -> None:
        return None

    app_mod.seed_catalog = _skip  # type: ignore[assignment]
    app_mod.project_triggers = _skip  # type: ignore[assignment]
    uvicorn.run(app_mod.create_app(), host="127.0.0.1", port=port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
