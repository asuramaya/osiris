"""One plain sentence about a piece of work, a question or a closing note.

The words agents write for each other are full of ids and file names, and a list of them cannot
be read at a glance. So whoever writes one may give a headline beside it: one sentence for a
person. It is the writer's own; nothing here makes one up. One that breaks the rules is refused
with a sentence that says how to write it. A missing one is only pointed out.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

import asyncpg

LIMIT = 110
HOW = (f"Write one plain sentence that a person understands at a glance, at most {LIMIT} "
       "letters, like 'The nightly backup has not run since Tuesday'. Leave out ids, commit "
       "hashes, file names and the words thread and obligation.")
MISSING = (f"No headline given: headline= takes one plain sentence (at most {LIMIT} letters) for "
           "the operator's list.")

# A question for the person is easier to answer when it says what the writer recommends and what
# changes for them. Only pointed out, in one line; the question is sent as it is.
_RECOMMENDS = re.compile(
    r"\brecommend|\bi suggest\b|\bmy advice\b|\bi propose\b|\bmy proposal\b", re.I)
_CHANGES = re.compile(
    r"\bwhat changes\b|\bchanges for you\b|\bif you (?:say|answer|agree|choose)\b|"
    r"\bif (?:yes|no)\b", re.I)


def advice_missing(body: str) -> str | None:
    """One plain line when a question for the person says neither what is recommended nor what
    changes for them, or only one of the two; nothing when it has both."""
    text = str(body or "")
    checks = (("recommendation", _RECOMMENDS), ("word on what changes for the person", _CHANGES))
    lacks = [name for name, pattern in checks if not pattern.search(text)]
    if not lacks:
        return None
    return ("This question has no " + " and no ".join(lacks) + ": it is sent as it is. Next time "
            "end it with 'Recommended: ...' and 'What changes: ...' so the person can answer in "
            "one word.")


_FILES = ("bash|cfg|conf|css|csv|db|html?|ini|ipynb|java|jsonl?|jsx?|lock|log|md|mjs|pdf|php|png|"
          "jpe?g|py|rb|rs|service|sh|sql|svg|timer|toml|tsx?|txt|xml|ya?ml|zip")
_BAD: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("an id", re.compile(
        r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b|(?<!\w)#\d+\b|"
        r"\b(?:agent|seat|thread|decision|message|commit|repo|ref|project):\S+", re.I)),
    ("an id or a commit hash", re.compile(
        r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b", re.I)),
    ("a file name", re.compile(
        rf"(?<!\S)[(\"'`]?(?:~|\.{{0,2}})/\w\S*|\b[a-z_][\w.-]*/[a-z_][\w.-]*/[a-z_][\w./-]*|"
        rf"(?<![\w.-])(?!(?:node|next|vue|three|nuxt|express|d3)\.js\b)"
        rf"[\w-]+\.(?:{_FILES})\b", re.I)),
    ("a word only agents use", re.compile(
        r"\bstate[ -]of[ -]the[ -]board\b|\bthreads?\b|\bobligations?\b", re.I)),
)
_STOP = re.compile(r"(\S+?)[.!?][\"')]*\s+[\"'(]*(\w)")
_SHORT = {"mr", "mrs", "ms", "dr", "st", "vs", "no", "approx", "e.g", "i.e", "etc", "inc"}


def checked(text: Any) -> str | None:
    """The headline as it is kept, or None when none was given. Raises ValueError, in words that
    say how to write one, when it breaks a rule."""
    if text is None:
        return None
    if not isinstance(text, str):
        raise ValueError(f"The headline must be text. {HOW}")
    line = text.strip()
    if not line:
        return None
    if len(line.splitlines()) > 1:
        raise ValueError(f"The headline has more than one line. {HOW}")
    line = re.sub(r"\s+", " ", line)
    if not line.isprintable():
        raise ValueError(f"The headline holds characters that cannot be shown. {HOW}")
    if len(line) > LIMIT:
        raise ValueError(f"The headline has {len(line)} letters. {HOW}")
    for what, pattern in _BAD:
        if (found := pattern.search(line)) is not None:
            raise ValueError(f"The headline holds {what} ({found.group(0).strip()!r}). {HOW}")
    if any(m.group(2).isupper() and m.group(1).lower().lstrip("(\"'") not in _SHORT
           for m in _STOP.finditer(line)):
        raise ValueError(f"The headline has more than one sentence. {HOW}")
    return line


async def put(actions: Any, oid: Any, text: str | None, source: str) -> None:
    """Keep an already checked headline on a record; a later one takes its place. It says again
    what is there, so no clock that asks when somebody last worked on the record counts it."""
    if text is not None:
        await actions.assert_property(oid, "headline", text, source, datetime.now(UTC), 0.9,
                                      evidence_class="self_declared")


async def of(pool: asyncpg.Pool, ids: list[Any]) -> dict[str, str]:
    """{record id: its headline}, for those that have one. A headline older than a correction of
    the summary is left out: it says what turned out not to be so."""
    if not ids:
        return {}
    rows = await pool.fetch(
        "SELECT h.id, h.text FROM (SELECT DISTINCT ON (a.object_id) a.object_id AS id, "
        " a.value #>> '{}' AS text, a.observed_at AS at FROM current_assertions a "
        " WHERE a.object_id = ANY($1::uuid[]) AND a.name='headline' "
        " ORDER BY a.object_id, a.confidence DESC, a.observed_at DESC, a.id DESC) h "
        "WHERE NOT EXISTS (SELECT 1 FROM current_assertions c WHERE c.object_id=h.id "
        " AND c.name='corrected_summary' AND c.observed_at > h.at)", [str(i) for i in ids])
    return {str(r["id"]): r["text"] for r in rows if r["text"]}
