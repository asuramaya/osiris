#!/usr/bin/env python3
"""The agents in no project: placed where that is certain, or taken out of the lists (see
src/orchestrator/nameless_agents.py). Nothing is written without --apply, and until then the
database connection itself is read-only.

  1. look:           python scripts/file_nameless_agents.py list
  2. do it:          python scripts/file_nameless_agents.py list --label NAME --apply
  3. take it back:   python scripts/file_nameless_agents.py undo --label NAME --apply
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
from collections import defaultdict

from src.actions.core import Actions
from src.config.dev_env import DEV_DATABASE_URL, refuse_silent_live_db
from src.db.pool import create_pool
from src.orchestrator.lineage import link_helpers_to_their_agents
from src.orchestrator.nameless_agents import carry_out, first_asked, plan, undo

SAID = {"place": "to be placed", "pass": "out of the lists", "keep": "left as it is"}


async def _run(args: argparse.Namespace) -> int:
    if refusal := refuse_silent_live_db("file_nameless_agents"):
        print(refusal, file=sys.stderr)
        return 1
    dsn = os.environ.get("DATABASE_URL") or DEV_DATABASE_URL
    if not args.apply:
        dsn += ("&" if "?" in dsn else "?") + "default_transaction_read_only=on"
    pool = await create_pool(dsn, min_size=1, max_size=2,
                             application_name="osiris-script:file-nameless-agents")
    try:
        if args.do == "undo":
            if not args.apply:
                print("nothing done: add --apply to take back the run", args.label)
                return 0
            print("taken back:", await undo(Actions(pool), args.label))
            return 0
        n = await link_helpers_to_their_agents(Actions(pool), dry_run=not args.apply)
        print(f"{n} helper(s) {'were' if args.apply else 'would be'} linked to the agent whose "
              "session they ran in; they then belong where it does")
        rows = await plan(pool, keep=set(args.keep))
        print(f"{len(rows)} agent(s) in no project")
        groups = defaultdict(list)
        for r in rows:
            groups[r["verdict"], r["what"], r["why"].partition(":")[0]].append(r)
        for (verdict, what, why), some in sorted(groups.items()):
            print(f"\n{len(some):4}  {SAID[verdict]}: {what}{', ' + why if why else ''}")
            for r in some if args.all else some[:10]:
                more = [f"to {r['project']}" if r["project"] else r["why"].partition(": ")[2],
                        first_asked(r["chat"])]
                print(f"      {r['at']:%Y-%m-%d}  {r['canonical']:34}  "
                      + "  ".join(m for m in more if m))
        if args.apply:
            print("done:", await carry_out(Actions(pool), rows, args.label))
        else:
            print("dry run: nothing was written")
        return 0
    finally:
        await pool.close()


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("do", choices=("list", "undo"))
    p.add_argument("--label", help="names the run, so it can be taken back")
    p.add_argument("--keep", action="append", default=[], metavar="AGENT",
                   help="leave this one as it is and list it (may be given more than once)")
    p.add_argument("--all", action="store_true", help="every one, not ten of each kind")
    p.add_argument("--apply", action="store_true", help="write; without it nothing is")
    args = p.parse_args()
    if not args.label and (args.apply or args.do == "undo"):
        p.error("this needs --label")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
