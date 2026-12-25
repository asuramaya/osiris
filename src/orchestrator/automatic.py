"""Which open pieces of work a program wrote, not an agent or a person.

A record says who wrote each of its values. A note is a program's when a program wrote its words
and nobody else has since reworded it, said what it is or given it to someone: from then on it is
theirs. An unknown writer counts as a person, so nothing of theirs is ever hidden by mistake.
"""
from __future__ import annotations

PROGRAMS = ("landing-auditor", "revisit-determinism", "task_sync", "git-memory",
            "fleet-observer", "half-heal-batch-repair")
PROGRAMS_LIKE = ("cron:%", "system:%", "boot:%", "deploy:%", "miner:%", "migration:%",
                 "hygiene:%", "heal:%", "backfill:%", "%-miner", "%-auditor", "%-detect",
                 "%-heal", "%-backfill")
_WORDS = ("summary", "corrected_summary", "kind", "owner")


def _list(values: tuple[str, ...]) -> str:
    return "ARRAY[" + ",".join(f"'{v}'" for v in values) + "]"


def is_program_sql(column: str) -> str:
    """SQL: this writer is a program."""
    return (f"(COALESCE({column}, '') = ANY({_list(PROGRAMS)}) "
            f"OR COALESCE({column}, '') LIKE ANY({_list(PROGRAMS_LIKE)}))")


def automatic_sql(oid: str, also: tuple[str, ...] = ()) -> str:
    """SQL: the record `oid` was written by a program, and none of its words (nor `also`) were
    written by anyone else."""
    who = is_program_sql("w.source_id")
    return (f"(EXISTS (SELECT 1 FROM current_assertions w WHERE w.object_id={oid} "
            f"AND w.name='summary' AND {who}) AND NOT EXISTS (SELECT 1 FROM current_assertions w "
            f"WHERE w.object_id={oid} AND w.name = ANY({_list(_WORDS + also)}) AND NOT {who}))")
