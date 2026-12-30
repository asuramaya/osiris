#!/usr/bin/env python3
"""Decisions and references in no project: placed where a fact says so (see
src/orchestrator/placing.py). Nothing is written without --apply, and until then the database
connection itself is read-only.

  1. look:           python scripts/place_by_fact.py list
  2. do it:          python scripts/place_by_fact.py list --label NAME --apply
  3. take it back:   python scripts/place_by_fact.py undo --label NAME --apply

--not-alone leaves out the decisions that rest on their commits only (writer not known)."""
from __future__ import annotations

import argparse
import asyncio
import sys
from collections import defaultdict

from src.actions.core import Actions
from src.config.dev_env import refuse_silent_live_db, resolve_database_url
from src.db.pool import create_pool
from src.orchestrator.placing import carry_out, plan, undo


async def _run(args: argparse.Namespace) -> int:
    if refusal := refuse_silent_live_db("place_by_fact"):
        print(refusal, file=sys.stderr)
        return 1
    dsn = resolve_database_url()
    if not args.apply:
        dsn += ("&" if "?" in dsn else "?") + "default_transaction_read_only=on"
    pool = await create_pool(dsn, min_size=1, max_size=2,
                             application_name="osiris-script:place-by-fact")
    try:
        if args.do == "undo":
            if not args.apply:
                print("nothing done: add --apply to take back the run", args.label)
                return 0
            print("taken back:", await undo(Actions(pool), args.label))
            return 0
        rows = await plan(pool)
        go = [r for r in rows if r["to"] and not (args.not_alone and r["alone"])]
        print(f"{len(rows)} decision(s) and reference(s) in no project, {len(go)} to be placed")
        groups = defaultdict(list)
        for r in rows:
            groups[(0 if r["to"] and not r["alone"] else 1 if r["to"] else 2,
                    r["type"], r["project"] or r["why"].partition(":")[0])].append(r)
        titles = ("TO BE PLACED", "TO BE PLACED, on the commits alone: the writer is not known",
                  "LEFT AS THEY ARE")
        if args.not_alone:
            titles = (titles[0], "LEFT OUT (--not-alone): only the commits speak", titles[2])
        last = -1
        for (n, kind, what), some in sorted(groups.items()):
            if n != last:
                print(f"\n{titles[n]}: {sum(len(g) for k, g in groups.items() if k[0] == n)}")
                last = n
            print(f"\n{len(some):4}  {kind}, {what}")
            for r in some:
                print(f"      {str(r['id'])[:8]}  {r['at']:%Y-%m-%d}  {r['words'][:60]:60}  "
                      f"{r['why']}")
        if args.apply:
            print("\ndone:", await carry_out(Actions(pool), go, args.label), "placed")
        else:
            print("\ndry run: nothing was written")
        return 0
    finally:
        await pool.close()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("do", choices=("list", "undo"))
    p.add_argument("--label", help="names the run, so it can be taken back")
    p.add_argument("--not-alone", action="store_true",
                   help="leave out what rests on commits only")
    p.add_argument("--apply", action="store_true", help="write; without it nothing is")
    args = p.parse_args()
    if (args.apply or args.do == "undo") and not args.label:
        p.error("--label is needed to write or to take back")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    sys.exit(main())
