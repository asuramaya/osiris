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


# What a person reads when a program stands where a name would.
_CALLED = {"landing-auditor": "Landing check", "half-heal-detect": "Check for half repaired agents",
           "session-miner": "Reader of the conversations"}


def is_program(source: str | None) -> bool:
    """The same answer as `is_program_sql`, for one writer that was read already."""
    said = source or ""
    return said in PROGRAMS or any(
        said.startswith(p[:-1]) if p.endswith("%") else said.endswith(p[1:])
        for p in PROGRAMS_LIKE)


def called(source: str) -> str:
    """A program in words."""
    return _CALLED.get(source) or " ".join(
        ["Program", source.replace(":", " ").replace("-", " ").replace("_", " ")])


# What an agent's own hooks send in its name: the line a stop leaves, the notice of a new
# generation. One pattern, for Python and for the database.
NOTICE = (r"^(?:stopping; |[\w.-]+ just [\w ]+, new generation agent:|"
          r"[\w.-]+'s (?:memory was condensed|conversation was cleared|memory was renewed); |"
          r"smoke:|OBLIGATION |NO-REGROW |obligation )")
# How the handoff begins that a hook writes when nobody wrote one before the memory was condensed.
_MACHINE_HANDOFF = "MACHINE-MINTED%"


def not_a_notice_sql(words: str) -> str:
    """SQL: these words are the writer's own, not a hook's in its name."""
    return f"({words} !~ $w${NOTICE}$w$ AND {words} NOT LIKE '{_MACHINE_HANDOFF}')"


def machine_handoff_sql(alias: str) -> str:
    """SQL: this object is a handoff that a hook wrote, in an agent's name."""
    return (f"({alias}.type = 'Decision' AND EXISTS (SELECT 1 FROM current_assertions h "
            f"  WHERE h.object_id = {alias}.id AND h.name = 'summary' "
            f"  AND h.value #>> '{{}}' LIKE '{_MACHINE_HANDOFF}'))")


def closed_sql(alias: str) -> str:
    """SQL: this object is a piece of work that is closed."""
    return (f"({alias}.type = 'Thread' AND COALESCE((SELECT s.value #>> '{{}}' "
            f"  FROM current_assertions s WHERE s.object_id = {alias}.id AND s.name = 'status' "
            "   ORDER BY s.confidence DESC, s.observed_at DESC, s.id DESC LIMIT 1), 'open') "
            "  <> 'open')")


def closed_note_sql(alias: str) -> str:
    """SQL: the same, and a program wrote it."""
    return f"({closed_sql(alias)} AND {automatic_sql(alias + '.id')})"
