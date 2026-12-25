"""How the open format behaves at size: time and memory of export and import, and of orient and
search on the receiving side, for a made-up graph of N records with about ten facts each.

One throwaway Postgres container (started and stopped here, never the live graph). Each phase
runs in its own process so its peak memory is its own. Run from the repo root:

    PYTHONPATH=. .venv/bin/python scripts/open_format_size.py 5000

Prints one JSON line per phase."""

from __future__ import annotations

import asyncio
import json
import os
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

LIVE_PORT = "5601"
HERE = str(Path(__file__).resolve())


def _mb(path: str) -> float:
    return round(Path(path).stat().st_size / 1e6, 1)


def _peak_mb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1)


def _report(phase: str, began: float, **extra: Any) -> None:
    print(json.dumps({"phase": phase, "seconds": round(time.monotonic() - began, 1),
                      "peak_memory_mb": _peak_mb(), **extra}), flush=True)


async def _pool(dsn: str) -> Any:
    from src.db.pool import create_pool

    if f":{LIVE_PORT}/" in dsn:
        raise SystemExit("refusing: that is the live graph's port")
    return await create_pool(dsn)


_DECISION = ("summary", "kind", "rationale", "protocol", "source_model", "unlinked_because",
             "project", "legacy_task_ref", "superseded_because", "is_handoff")
_THREAD = ("summary", "status", "kind", "owner", "severity", "arc", "branch", "resolved_in",
           "resolved_because", "stale_after")


async def phase_gen(dsn: str, n: int) -> None:
    """N made-up records with ten facts each, written by plain SQL on a throwaway database."""
    began = time.monotonic()
    pool = await _pool(dsn)
    try:
        await pool.execute(
            "INSERT INTO objects (type, canonical, created_at) "
            "SELECT 'SoftwareProject', 'sizeproj', now() ON CONFLICT DO NOTHING")
        await pool.execute(
            "INSERT INTO objects (type, canonical, created_at) "
            "SELECT CASE WHEN i % 5 < 3 THEN 'Decision' ELSE 'Thread' END, "
            "       'size-' || i, now() - (i || ' seconds')::interval "
            "FROM generate_series(1, $1) i", n)
        for typ, names in (("Decision", _DECISION), ("Thread", _THREAD)):
            await pool.execute(
                "INSERT INTO assertions (object_id, name, value, source_id, observed_at, "
                "confidence, evidence_class) "
                "SELECT o.id, n.name, "
                "  to_jsonb(CASE WHEN n.name='is_handoff' THEN 'false' "
                "                WHEN n.name='status' THEN 'resolved' "
                "                ELSE 'made-up ' || n.name || ' of ' || o.canonical || "
                "                     ' lorem ipsum dolor sit amet consectetur' END), "
                "  'agent:gen' || (substr(o.canonical, 6)::int % 50), "
                "  now() - (substr(o.canonical, 6)::int || ' seconds')::interval, 0.9, "
                "  'self_declared' "
                "FROM objects o, unnest($2::text[]) AS n(name) "
                "WHERE o.type=$1 AND o.canonical LIKE 'size-%'", typ, list(names))
        await pool.execute(
            "INSERT INTO links (from_id, to_id, type, source_id, first_seen, last_seen, "
            "confidence) "
            "SELECT o.id, p.id, 'in_repo', 'agent:gen0', now(), now(), 0.9 "
            "FROM objects o, objects p WHERE o.canonical LIKE 'size-%' AND p.canonical='sizeproj'")
        counts = {t: await pool.fetchval(f"SELECT count(*) FROM {t}")
                  for t in ("objects", "assertions", "links")}
    finally:
        await pool.close()
    _report("generate", began, **counts)


async def phase_export(dsn: str, path: str) -> None:
    from src.orchestrator import open_format as of

    began = time.monotonic()
    pool = await _pool(dsn)
    try:
        out = await of.export_records(pool, Path(path), overwrite=True)
    finally:
        await pool.close()
    _report("export", began, records=out["object"], facts=out["assertion"], links=out["link"],
            file_mb=_mb(path))


async def phase_import(dsn: str, path: str) -> None:
    from src.orchestrator import open_format as of

    began = time.monotonic()
    pool = await _pool(dsn)
    try:
        rep = await of.import_records(pool, Path(path))
    finally:
        await pool.close()
    _report("import", began, records=rep.created_objects, facts=rep.created_assertions,
            links=rep.created_links)


async def phase_again(dsn: str, path: str) -> None:
    from src.orchestrator import open_format as of

    began = time.monotonic()
    pool = await _pool(dsn)
    try:
        rep = await of.import_records(pool, Path(path))
    finally:
        await pool.close()
    _report("second import", began, changed=rep.changed(), present=rep.present_assertions)


async def phase_read(dsn: str, which: str) -> None:
    from src import mcp_server as srv
    from src.orchestrator import compositions as comp

    pool = await _pool(dsn)
    srv._pool = pool
    try:
        began = time.monotonic()
        out = await srv.orient(project="sizeproj")
        _report(f"orient ({which})", began, bytes=len(json.dumps(out, default=str)),
                imported=out.get("imported_from_files"))
        for q in ("lorem", "made-up rationale of size-77"):
            began = time.monotonic()
            res = await comp.run_spec(pool, {"op": "function", "name": "search",
                                             "args": {"q": q}}, None, name="search")
            _report(f"search {q!r} ({which})", began, hits=len(res["items"]["hits"]))
    finally:
        await pool.close()


def _child(*args: str) -> None:
    proc = subprocess.run(  # noqa: S603 - this very script, with arguments we built
        [sys.executable, HERE, *args], env={**os.environ, "PYTHONPATH": "."},
        capture_output=True, text=True, timeout=7200, check=False)
    for line in proc.stdout.splitlines():
        if line.startswith("{"):
            print(line, flush=True)
    if proc.returncode != 0:
        print(proc.stderr[-2000:], file=sys.stderr)
        raise SystemExit(f"phase {args[0]} failed")


def main(argv: list[str]) -> None:
    if argv and argv[0] == "phase":
        name, dsn, arg = argv[1], argv[2], argv[3]
        if name == "gen":
            asyncio.run(phase_gen(dsn, int(arg)))
        else:
            asyncio.run({"export": phase_export, "import": phase_import, "again": phase_again,
                         "read": phase_read}[name](dsn, arg))
        return
    n = int(argv[0]) if argv else 5000
    from tests.host_containers import start_postgres

    pg = start_postgres()
    work = Path(tempfile.mkdtemp(prefix="open-format-size-"))
    try:
        base = f"postgresql://test:test@{pg.get_container_host_ip()}:{pg.get_exposed_port(5432)}"
        if f":{LIVE_PORT}" in base:
            raise SystemExit("refusing: that is the live graph's port")
        subprocess.run(  # noqa: S603
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            env={**os.environ, "DATABASE_URL": base + "/test"}, check=True,
            capture_output=True, timeout=600)
        seed = ("import asyncio,sys\nfrom src.actions.core import Actions\n"
                "from src.db.pool import create_pool\nfrom src.ontology.catalog import "
                "seed_catalog\nasync def m():\n p=await create_pool(sys.argv[1])\n "
                "await seed_catalog(Actions(p))\n await p.close()\nasyncio.run(m())\n")
        subprocess.run([sys.executable, "-c", seed, base + "/test"],  # noqa: S603
                       env={**os.environ, "PYTHONPATH": "."}, check=True, timeout=600)
        import psycopg

        with psycopg.connect(base + "/test", autocommit=True) as c:
            c.execute("CREATE DATABASE dst TEMPLATE test")
        src, dst, path = base + "/test", base + "/dst", str(work / "size.jsonl")
        print(json.dumps({"records": n, "template_ready": True}), flush=True)
        _child("phase", "gen", src, str(n))
        _child("phase", "read", src, "source graph")
        _child("phase", "export", src, path)
        _child("phase", "import", dst, path)
        _child("phase", "again", dst, path)
        _child("phase", "read", dst, "receiving graph")
    finally:
        pg.stop()  # only the container this script started
        for f in work.glob("*"):
            f.unlink()
        work.rmdir()


if __name__ == "__main__":
    main(sys.argv[1:])
