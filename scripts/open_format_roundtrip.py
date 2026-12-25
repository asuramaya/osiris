"""The proof for "your record is yours to take elsewhere".

Two empty throwaway Postgres servers (containers this script starts and stops). On the first, a
small made-up project is recorded: a ruling, a finding, an open promise, a handoff, a piece of
evidence. It is exported to one text file. The file is imported into the second server, an
agent there finds it by search and says who claimed it, and a second import changes nothing.

Never touches the live graph: both servers are new, and the script refuses any address on the
live graph's port. Needs Docker (the same images the test suite uses). Run from the repo root:

    PYTHONPATH=. .venv/bin/python scripts/open_format_roundtrip.py

Prints one line per step; exits 0 only when every step held. Takes well under a minute."""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

LIVE_PORT = "5601"
CLAIMED_BY = "agent:first-server"


def say(step: str, ok: bool, detail: str = "") -> None:
    print(f"{'ok  ' if ok else 'FAIL'} {step}{': ' + detail if detail else ''}", flush=True)
    if not ok:
        raise SystemExit(1)


async def _prepare(pg: Any) -> str:
    """A migrated, empty server with the type catalog and nothing else. The migration runs as
    its own process so two servers can be prepared at the same time."""
    from src.actions.core import Actions
    from src.db.pool import create_pool
    from src.ontology.catalog import seed_catalog

    dsn = (f"postgresql://test:test@{pg.get_container_host_ip()}:"
           f"{pg.get_exposed_port(5432)}/test")
    if f":{LIVE_PORT}/" in dsn:
        raise SystemExit("refusing: that is the live graph's port")
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "alembic", "upgrade", "head",
        env={**os.environ, "DATABASE_URL": dsn},
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
    if await asyncio.wait_for(proc.wait(), 200) != 0:
        raise SystemExit("the migration failed")
    pool = await create_pool(dsn)
    try:
        await seed_catalog(Actions(pool))
    finally:
        await pool.close()
    return dsn


async def main() -> None:
    from src.actions.core import Actions
    from src.db.pool import create_pool
    from src.orchestrator import compositions as comp
    from src.orchestrator import open_format as of
    from src.orchestrator.capture import open_thread, record_decision
    from src.orchestrator.recall import recall
    from tests.host_containers import start_postgres

    began = time.monotonic()
    servers: list[Any] = []
    work = Path(tempfile.mkdtemp(prefix="open-format-"))
    try:
        for _ in range(2):  # one after the other: the library's cleaner starts only once
            servers.append(await asyncio.to_thread(start_postgres))
        first_dsn, second_dsn = await asyncio.gather(_prepare(servers[0]), _prepare(servers[1]))
        say("two empty servers up", first_dsn != second_dsn,
            f"{time.monotonic() - began:.0f}s")

        # -- server one: a small made-up project, recorded the ordinary way
        one = await create_pool(first_dsn)
        a = Actions(one)
        try:
            await record_decision(a, "Keep the harbour ledger plain text", kind="ruling",
                                  rationale="a plain file outlives any program", repo="harbour",
                                  source=CLAIMED_BY)
            await record_decision(a, "The ledger survives a copy to a second machine",
                                  kind="finding", repo="harbour", source=CLAIMED_BY)
            await record_decision(a, "STATE OF THE BOARD: ledger format settled, import next",
                                  kind="handoff", repo="harbour", source=CLAIMED_BY)
            await open_thread(a, "Write the harbour ledger import", repo="harbour",
                              source=CLAIMED_BY)
            out = work / "harbour.osiris.jsonl"
            counts = await of.export_records(one, out)
            say("exported from server one", counts["object"] >= 5,
                f"{counts['object']} records, {counts['assertion']} facts, "
                f"{counts['link']} links, file {out.stat().st_size} bytes")
        finally:
            await one.close()

        # -- server two: empty, then the file
        two = await create_pool(second_dsn)
        try:
            empty = await two.fetchval("SELECT count(*) FROM objects WHERE type<>'Type'")
            say("second server is empty", empty == 0)
            rep = await of.import_records(two, out)
            say("imported", rep.created_objects == counts["object"] and rep.kept_apart == 0,
                f"{rep.created_objects} records, {rep.created_assertions} facts")
            again = await of.import_records(two, out)
            say("second import changes nothing", again.changed() == 0)

            res = await comp.run_spec(two, {"op": "function", "name": "search",
                                            "args": {"q": "ledger"}}, None, name="search")
            hits = [h for h in res["items"]["hits"] if h.get("from_file")]
            say("an agent on server two finds it by search", len(hits) >= 4, f"{len(hits)} hits")
            who = {h["from_file"]["claimed_by"] for h in hits}
            labels = {h["from_file"]["label"] for h in hits}
            say("and says who claimed it", who == {CLAIMED_BY}, "; ".join(sorted(labels)))
            ruling = next(h for h in hits if "plain text" in h["snippet"])
            rec = await recall(two, ruling["id"])
            say("recall shows it as from a file, not as a ruling here",
                "from_file" in rec and rec.get("kind") is None and
                rec["written_by"]["agent"] is None)
            n = await of.count_imported(two)
            say("orient would show one count line, no list", n == counts["object"],
                f"{n} records imported from files; search finds them")
        finally:
            await two.close()
        say("whole run", time.monotonic() - began < 60, f"{time.monotonic() - began:.0f}s")
    finally:
        for pg in servers:
            try:
                pg.stop()  # only the containers this script started
            except Exception as exc:  # noqa: BLE001 - report, keep stopping the rest
                print(f"could not stop a container: {exc}", file=sys.stderr)
        await asyncio.to_thread(shutil.rmtree, work, True)


if __name__ == "__main__":
    asyncio.run(main())
