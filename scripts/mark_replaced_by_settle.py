#!/usr/bin/env python3
"""Mark the decisions settle was told are replaced, and did not mark (see
src/orchestrator/replaced_by_settle.py). Nothing is written without --apply, and until then the
database connection itself is read-only.

  1. collect the pairs from session files (reads only, no database):
       python scripts/mark_replaced_by_settle.py collect pairs.json SESSION_FILE...
  2. look at the list, old and new side by side:
       python scripts/mark_replaced_by_settle.py list pairs.json
  3. write it, under a label:
       python scripts/mark_replaced_by_settle.py list pairs.json --label NAME --apply
  4. take a whole run back:
       python scripts/mark_replaced_by_settle.py undo NAME --apply
"""
from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import os
import sys
import textwrap
from pathlib import Path
from typing import Any

from src.actions.core import Actions
from src.config.dev_env import DEV_DATABASE_URL, refuse_silent_live_db
from src.db.pool import create_pool
from src.orchestrator.replaced_by_settle import mark, plan, read_pairs, unmark


def _show(row: dict[str, object]) -> str:
    cut = [textwrap.shorten(str(row[k]), 150) for k in ("old_summary", "new_summary")]
    state = f"SKIP, {row['skip']}" if row["skip"] else "would be marked"
    return (f"{str(row['at'])[:16]}  {state}{'  (handoff)' if row['handoff'] else ''}\n"
            f"  old {str(row['old'])[:8]}  {cut[0]}\n  new {str(row['new'])[:8]}  {cut[1]}\n")


async def _run(args: argparse.Namespace, pairs: list[dict[str, Any]]) -> int:
    if refusal := refuse_silent_live_db("mark_replaced_by_settle"):
        print(refusal, file=sys.stderr)
        return 1
    dsn = os.environ.get("DATABASE_URL") or DEV_DATABASE_URL
    if not args.apply:
        dsn += ("&" if "?" in dsn else "?") + "default_transaction_read_only=on"
    pool = await create_pool(dsn, min_size=1, max_size=2,
                             application_name="osiris-script:mark-replaced-by-settle")
    try:
        if args.do == "undo":
            if not args.apply:
                print("nothing done: add --apply to take back the run", args.label)
                return 0
            print(f"{await unmark(Actions(pool), args.label)} decision(s) are current again")
            return 0
        rows = await plan(pool, pairs)
        print("\n".join(map(_show, rows)))
        ready = [r for r in rows if not r["skip"]]
        marked = sum(bool(r["handoff"]) for r in ready)
        print(f"{len(rows)} pair(s): {len(ready)} to mark ({marked} of them handoffs), "
              f"{len(rows) - len(ready)} skipped")
        if args.apply:
            done = await mark(Actions(pool), rows, args.label)
            print(f"marked {done} under the label {args.label}")
        else:
            print("dry run: nothing was written")
        return 0
    finally:
        await pool.close()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="do", required=True)
    c = sub.add_parser("collect")
    c.add_argument("pairs")
    c.add_argument("files", nargs="+")
    for name, what in (("list", "pairs"), ("undo", "label")):
        s = sub.add_parser(name)
        s.add_argument(what)
        s.add_argument("--apply", action="store_true", help="write; without it nothing is")
        if name == "list":
            s.add_argument("--label", help="names this run, so it can be taken back")
    args = p.parse_args()
    if args.do == "collect":
        opened = (Path(f).open(errors="replace") for f in args.files)
        pairs = read_pairs(itertools.chain.from_iterable(opened))
        Path(args.pairs).write_text(json.dumps(pairs, indent=1))
        print(f"{len(pairs)} pair(s) written to {args.pairs}")
        return 0
    if args.do == "list" and args.apply and not args.label:
        p.error("--apply needs --label, so the run can be taken back")
    pairs = json.loads(Path(args.pairs).read_text()) if args.do == "list" else []
    return asyncio.run(_run(args, pairs))


if __name__ == "__main__":
    raise SystemExit(main())
