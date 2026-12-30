# ruff: noqa: E501
"""One rule for the title of a line that stands for a thing: a thread in Work, a question on Global, a
message in a project's page, a conversation in Messages.

The title is the writer's own headline where one was written. Otherwise it is the first whole thought of the
text in plain words: what stands in front of the words and is not part of them (who says it, "NEW JOB", a bare
commit or mail number, a file path, a date, a list mark) is taken off, the first sentence is taken, and a
sentence that is too long is cut at a clause or a word, never in the middle of a word, with an ellipsis."""
from __future__ import annotations

import hashlib
import re

LIMIT = 110
SHORTEST = 15           # a first sentence shorter than this is joined with the next one

# Labels that look like a speaker's name followed by a colon but are not a person.
_NOT_A_NAME = frozenset({
    "note", "notes", "hash", "decision", "question", "warning", "done", "failed", "fix", "todo", "update", "result",
    "results", "summary", "problem", "why", "what", "how", "step", "steps", "plan", "idea", "ask", "answer", "next",
    "status", "context", "goal", "mend", "found", "proof", "test", "tests", "before", "after", "now", "today", "also"})

_SHOUT = re.compile(r"^(operator decision|operator approvals?|owner [a-z]+)[^:]*:\s*", re.I)
_SPEAKER = re.compile(r"^([A-Z][\w-]{1,24})(?:\s*(?:->|→|to)\s*[A-Z][\w-]{1,24})?\s*:\s+")
# "NEW JOB, ...", "GO ON NOW ...", "JOB 1: ...", "MEND FIRST, ...": an order's heading
_ORDER = re.compile(r"^(?:GO ON NOW|NEW JOB|JOB NOW|MEND FIRST|START NOW)\b")
_CAPS_LABEL = re.compile(r"^[A-Z][A-Z']+(?:\s+[A-Z0-9][A-Z0-9']*){0,3}(?=\s*[,:(])")
_SUBJECT = re.compile(r"^(?:\s*[,:])\s*")
_HEX = r"#?(?=[0-9a-f]*\d)[0-9a-f]{7,40}\b"
_HEX_RE = re.compile(_HEX, re.I)
_COMMIT = re.compile(r"^(?:(?:commit|hash|mail|dm|message|msg)\s*:?\s+)?" + _HEX + r"[:,;.)]*\s*", re.I)
_COMMIT_SUBJECT = re.compile(r"^(" + _HEX + r"(?:(?:,\s*|\s+and\s+)" + _HEX + r")*)\s+(?=(?:is|are|was|were|has|have|goes|go|on|in|after|from)\b)", re.I)
_MAIL_NO = re.compile(r"^(?:(?:mail|dm|message|msg)\s+)?#?\d{4,6}(?:\s*(?:,|and|\+|/|&)\s*#?\d{4,6})*\b[:,;.)]*\s+", re.I)
# a thought that only says who answers which mails ("Ada on 27536, 27541.") says nothing
_WHO_ON_MAILS = re.compile(r"^[\w-]+\s+(?:on|answers|answering|to|for|re)\s+(?:(?:mails?|messages?|dm)\s+)?(?:#?\d{4,6}(?:\s*(?:,|and|\+|/|&)\s*)?)+[.:;]?$", re.I)
_POINT = re.compile(r"^\((\d{1,2})\)\s+(?=(?:is|are|was|were)\b)")
_PATH = re.compile(r"^(?:[~./]?[\w.@+-]+/)+[\w.@+-]*\.\w{1,6}(?::\d+)?[:,;]?\s+")
_DATE = re.compile(r"^\(?\d{4}-\d\d-\d\d\)?[:,;]?\s+")
_MARK = re.compile(r"^(?:[(\[]?(?:\d{1,2}|[a-z])[)\]][,:]?|[-*\u2022\u2013]|\d{1,2}\.)\s+(?!(?:is|are|was|were|has|have)\b)")
_FROM_TO = re.compile(r"^(?:From [\w-]+ to [\w-]+|[\w-]+ here)\.\s+")
_OPEN_QUOTE = "\"'‘“"


# ── Labels: what a line is called by the one who wrote it is not what it is about ─────────────────────────────────────────
# A heading (HANDOFF, STATE, OPERATOR owed, PINNED by operator), a branch with its hash, a speaker's name, a clause in capitals
# and the ids inside the words are taken off or made plain. Only what is shown changes: the text stays whole in the story and
# search still finds every word. What another column already says (who, day) is dropped; what it does not say (that it is a
# handoff, that it waits for the person) stays as a sign.
# A title never ends on one of these: the thought is not finished there
_OPEN_END = frozenset({"now", "is", "are", "was", "were", "at", "on", "to", "in", "of", "by", "with", "and", "or", "the", "a", "an",
                       "for", "from", "as", "than", "that", "which", "into", "until", "since", "after", "before", "then", "but", "so"})
_ACRONYMS = frozenset({"MCP", "API", "CLI", "NAS", "EQ", "PR", "UI", "URL", "HTTP", "SQL", "GPU", "CPU", "RAM", "DB", "ID", "OK", "GO", "SMP",
                       "DAW", "MIDI", "USB", "SSD", "TLS", "SSH", "CI", "AI", "UTC", "CST", "PIV", "FA", "MMS", "NHTSA", "US", "TX"})
_MACHINE = re.compile(r"^MACHINE-MINTED\b[^:]*(?:HANDOFF)?[^:]*:?")
_HEADING = re.compile(r"^(HANDOFF|STATE(?: OF THE BOARD)?)\b((?:[^:.]|(?<=\d):(?=\d)|(?<=\d)\.(?=\d)){0,90})(?:[:.]\s+|\s*\(|$)")
_LIVE = re.compile(r"^(?:LIVE\s*=\s*local main|Live and local main)\s*[=:]?\s*(?:" + _HEX + r")?\s*(?:\((.*)\))?\s*[:;,.]?\s*", re.I)
_OWED = re.compile(r"^(?:OPERATOR(?: [A-Z]+){0,2}\s+(?:owed|OWED)|OWED by [\w-]+)\b(?:\s*\([^)]*\))?\s*:?\s*")
_WAITS = re.compile(r"^(?:waits? for|needs?) you\s*[:\u2013-]\s*", re.I)   # a thread whose own title begins with what the list already says
_PINNED = re.compile(r"^(?:([A-Z]+) )?PINNED(?: by operator)?\s*(?:\([^)]*\)|\d{4}-\d\d-\d\d)?\s*:?\s*")
_SLUG = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)+(?:\s+[0-9a-f]{7,12})?(?:\s*\([^)]*\))?\s*[:,]\s+")
_SLUG_WORD = re.compile(r"^[a-z][a-z0-9]*(?:-[a-z0-9]+)+\s+(?=[0-9a-f]{7,12}\b)")
_DAY = re.compile(r"(\d{1,2} [A-Z][a-z]{2}(?: \d{4})?|\d{4}-\d\d-\d\d)")
_IDS_PAREN = re.compile(r"\s*\((?:[^()]*\b[0-9a-f]{7,16}\b[^()]*)\)")
_AT_HASH = re.compile(r"\b(?:at|on|of|from|base|tip|after|before|with|and|by)\s+" + _HEX, re.I)
_SEATS: frozenset[str] | None = None


def _seat_names() -> frozenset[str]:
    """The handles of the agents this machine knows (the folders of their seats): a lower-case name in front of a colon is
    taken off only for these and for the names a caller gives."""
    global _SEATS
    if _SEATS is None:
        try:
            from pathlib import Path
            _SEATS = frozenset(p.name.lower() for p in (Path.home() / ".osiris" / "seats").iterdir() if p.is_dir())
        except OSError:
            _SEATS = frozenset()
    return _SEATS


def _plain_words(t: str) -> int:
    t = re.sub(r"\S*/\S*", " ", _HEX_RE.sub(" ", t))
    return len([w for w in re.findall(r"[A-Za-z][a-z']{2,}", t) if w.lower() not in _FILLER])


def _sentence_case_caps(t: str) -> str:
    """Words written in capitals are said in plain letters (a run of two or more, and any word of five letters or more),
    keeping the short names that are always capitals."""
    def low(w: str) -> str:
        return w if w in _ACRONYMS else "-".join(p if p in _ACRONYMS else p.lower() for p in w.split("-"))
    word = r"[A-Z][A-Z0-9']*(?:-[A-Z][A-Z0-9']*)*"
    out = re.sub(rf"\b{word}(?:\s+[A-Z0-9][A-Z0-9']*(?:-[A-Z][A-Z0-9']*)*)+", lambda m: " ".join(low(w) for w in m.group(0).split(" ")), t)
    return re.sub(r"\b[A-Z][A-Z']{4,}\b", lambda m: low(m.group(0)), out)


def _labels(t: str, names: frozenset[str], owed_here: bool) -> tuple[str, str]:
    """(the words without their labels, the sign that stays in front of them)."""
    sign = ""
    if _MACHINE.match(t):
        return "", "A handoff the machine wrote when the memory was condensed"
    if m := _HEADING.match(t):
        rest = t[m.end():].strip()
        head = m.group(1)
        tail = re.sub(r"\d{1,2} [A-Z][a-z]{2}(?: \d{4})?|\d{4}-\d\d-\d\d|~?\d{1,2}:\d{2}|\b(?:CST|UTC|local|about|night|evening|morning|newer|takes|the|place|of|for|a|at|on|[A-Z]{1,2}\d*|g\d+)\b", " ", m.group(2))
        who = next((w for w in re.findall(r"[A-Za-z][\w-]{2,}", tail) if w.lower() in (names | _seat_names()) or w[:1].isupper()), "")
        word = who if who and not re.fullmatch(r"[IVXLC]+", who) else ""
        sign = ("Handoff" if head == "HANDOFF" else "State of the work") + (f" from {word[:1].upper() + word[1:]}" if word else "")
        day = _DAY.search(m.group(2))
        if _plain_words(rest) < 2:
            return "", sign + (f", {day.group(1)}" if day else "")
        t = rest
    elif (m := _LIVE.match(t)) and re.match(r"LIVE|Live and local", t):
        inner = (m.group(1) or "").strip() or t[m.end():].strip()
        sign = "State of the work"
        if _plain_words(inner) < 3:
            return "", sign + ", live main"
        t = inner
    elif m := _OWED.match(t):
        t, sign = t[m.end():].strip(), "" if owed_here else "Needs you"
    elif m := _WAITS.match(t):
        t, sign = t[m.end():].strip(), "" if owed_here else "Needs you"
    elif m := _PINNED.match(t):
        what = (m.group(1) or "").lower()
        t, sign = t[m.end():].strip() or what, "Pinned"
    for _ in range(3):
        if m := _SLUG.match(t):
            t = t[m.end():]
        elif m := _SLUG_WORD.match(t):
            t = t[m.end():]
        elif (m := re.match(r"^([a-z][a-z0-9]{2,20}):\s+(?=\S)", t)) and m.group(1) in (names | _seat_names()):
            t = t[m.end():]
        else:
            break
    return t.strip(), sign


_NO_SUBJECT = re.compile(r"(?:is|are|was|were|has|have|will|would|can|stays|stand|stands)\b", re.I)
# where an id was taken out of a sentence and nothing closes the place: a word that asks for its object, then a mark
_MEND_NOW = re.compile(r"\b(is|are) now,\s+(live|main)\b", re.I)
_HOLE = re.compile(
    r"\b(?:is|are) now\s*[,;:]|\b(?:is|are|was|were|at|on|of|by|with|and|or|to|in|for|from|as|the|a|an|your|my|its|their)\s*[,;:]"
    r"|[,;:]\s*[,;:]|\(\s*[,;:]|\(\s*\)|(?:^|[.;]\s+)(?:is|are|was|were)\b", re.I)


# Built once: `re.sub("..." + _HEX, ...)` inside the function looked every pattern up (and joined the open-end words
# anew) at each call, which was half the time of a list of hundreds of titles the first time they were asked for.
_ENDS_IN_ID = re.compile(r"\b(?:" + "|".join(sorted(_OPEN_END - {"and", "or"})) + r")\s+" + _HEX + r"\s*(?:$|[.;:(])", re.I)
_ID_EQUALS = re.compile(r"\s*=\s*" + _HEX + r"(?:\s*\([^()]*\))?", re.I)    # "Gate 62 = <hash> (tree ...)": the sign goes with the id
_ID_RANGE = re.compile(r"\s*" + _HEX + r"\.\." + _HEX, re.I)
_ID_LIST = re.compile(r"\s*:?\s*" + _HEX + r"(?:\s*(?:,|and|\+|&)\s*" + _HEX + r")+(?=\s*[;,.]|$)", re.I)   # "taken: <id>, <id>; ..." is "taken; ..."
_ID_ONE = re.compile(r"\s*" + _HEX, re.I)
_ID_LIKE = re.compile(r"[0-9a-fA-F]{7}")   # no run of seven hex letters: none of the id patterns above can match
_MARKS_AFTER_MARK = re.compile(r"([:,;])\s*([;,.])")
_COMMA_BEFORE_BRACKET = re.compile(r"(?<=[a-z]),\s*(?=\([A-Za-z]{3})")
_MANY_COMMAS = re.compile(r"(?:\s*,){2,}")
_SPACE_BEFORE_MARK = re.compile(r"\s+([,.;:)])")
_MANY_SPACES = re.compile(r"\s{2,}")
_COLON_BEFORE_BRACKET = re.compile(r"\s*:\s*(?=\()")
_EMPTY_BRACKET = re.compile(r"\s*\(\s*\)")
_HANGING = re.compile(r"\(\s*[;,:]|\(\s*\)|\b(?:is|are|was|were|and|or|of|at|on|by|with)\s*(?:$|[,.;:])|\b(?:is|are|was|were)\s+(?:and|or)\b|=\s*(?:$|[,.;(]|(?:in|on|at|and|of|with)\b)", re.I)


def _plain_ids(t: str) -> str:
    """The ids inside the words go: a bracket made of ids, "at <hash>", a bare hash."""
    was = t
    if _ID_LIKE.search(t):
        if _ENDS_IN_ID.search(t):
            return was       # a sentence that ends in its id (or goes on in a bracket) keeps the id: without it the thought stops on "now"
        t = _ID_EQUALS.sub("", t)
        t = _IDS_PAREN.sub("", t)
        t = _ID_RANGE.sub("", t)
        t = _ID_LIST.sub("", t)
        t = _AT_HASH.sub("", t)
        t = _ID_ONE.sub("", t)
    t = _MARKS_AFTER_MARK.sub(r"\2", t)
    t = _COMMA_BEFORE_BRACKET.sub(" ", t)
    t = _MANY_COMMAS.sub(",", t)
    t = _SPACE_BEFORE_MARK.sub(r"\1", t)
    t = _MANY_SPACES.sub(" ", t).strip(" ,;:")
    t = _MEND_NOW.sub(r"\1 \2 now", t)        # "Main is now, live" (the id stood after "now") is "Main is live now"
    if ": (" not in was and ":(" not in was:
        t = _COLON_BEFORE_BRACKET.sub(" ", t)   # "landed: (gate passed)" (the id stood after the colon) is "landed (gate passed)"
    if "(" not in was or not _EMPTY_BRACKET.search(was):
        t = _EMPTY_BRACKET.sub("", t)           # a bracket the ids emptied goes
    if any(m.group(0).lower() not in was.lower() for m in _HOLE.finditer(t)):
        return was                              # an id taken out leaves a hole the grammar cannot close: when unsure, the words stay as written
    # a sentence the ids leave hanging ("X is and ...") keeps its ids: they are then the honest words
    if _HANGING.search(t):
        return was
    return was if t.count("(") != t.count(")") else t


def _clean(text: str) -> str:
    t = re.sub(r"\[thread:[^\]]*\]", "", str(text or ""))
    t = re.sub(r"[*`#]+", "", t)
    return re.sub(r"\s+", " ", t).strip()


def _drop(pattern: re.Pattern[str], t: str) -> str:
    """The same as pattern.sub("", t) for a pattern that begins with ^: it looks at the front only and does
    not walk the whole text for a place the anchor cannot match."""
    m = pattern.match(t)
    return t[m.end():] if m else t


def _strip_front(t: str, names: frozenset[str]) -> str:
    """What stands in front of the words and is not part of them, taken off one thing at a time."""
    for _ in range(8):
        before = t
        t = _drop(_SHOUT, t)
        t = _drop(_FROM_TO, t)
        t = _drop(_ROMAN, t)
        if m := _SPEAKER.match(t):
            word = m.group(1).lower()
            if word in names or (word in _seat_names() and word not in _NOT_A_NAME and len(t) > m.end() + 12):
                t = t[m.end():]
        m = _ORDER.match(t) or _CAPS_LABEL.match(t)
        if m:
            colon = t[m.end():].lstrip().startswith(":")
            clause = None if colon else re.search(r"[:.]\s", t[m.end():m.end() + 100])
            t = t[m.end() + clause.end():] if clause else t[m.end():].lstrip(" ,:")
        if not _COMMIT_SUBJECT.match(t):   # a hash that is the subject of its sentence stays: the sentence is about that change
            t = _drop(_COMMIT, t)
        t = _drop(_MAIL_NO, t)
        if (without := _drop(_PATH, t)) == t or not _NO_SUBJECT.match(without.lstrip(" ,;:-")):
            t = without    # a path that is the subject of its sentence stays: without it the words begin with "is"
        t = _drop(_DATE, t)
        t = _drop(_MARK, t)
        t = t.lstrip(" ,;:-")
        if t == before:
            break
    return t.strip()


_SHORT_WORD = re.compile(r"(?:^|\s)(?:e\.g|i\.e|vs|etc|cf|no|approx|fig)$", re.I)
_NEXT_LETTER = re.compile(r"\S")


def _sentence_end(t: str, shortest: int = SHORTEST) -> int:
    """Where the first whole thought ends: at . ! or ? followed by a space and a capital, a digit, a quote or
    a bracket, not at a short word with a dot ("e.g.", "vs.") or in a number ("0.8 s")."""
    at = seen = quotes = 0
    for m in re.finditer(r"[.!?](?=\s|$)", t):
        end = m.end()
        # only what is new since the last mark is looked at: a long text without an end was read again
        # from its first letter at every mark
        quotes += t.count('"', seen, end)
        seen = end
        if _SHORT_WORD.search(t[max(0, m.start() - 8):m.start()]):
            continue
        if quotes % 2:   # inside a quotation: the thought goes on to its closing mark
            continue
        after = _NEXT_LETTER.search(t, end)
        if after and not re.match(r"[A-Z0-9\"'(\[‘“]", after.group(0)):
            continue
        if end - at < shortest or end < shortest:
            continue
        return end
    return len(t)


def _no_open_end(t: str) -> str:
    """A title that stops short (it ends in an ellipsis) does not stop on a word that opens a thought: the words are taken back."""
    if not t.endswith("\u2026"):
        return t
    body = t[:-1].rstrip()
    for _ in range(3):
        last = re.search(r"([A-Za-z']+)$", body)
        if last and last.group(1).lower() in _OPEN_END and len(body.split()) > 3:
            body = body[:last.start()].rstrip(" ,;:-\u2014")
        else:
            break
    return body + "\u2026"


def _cut(t: str, limit: int) -> str:
    """At most `limit` letters, ending at a clause or a word: never inside a word."""
    if len(t) <= limit:
        return t
    head = t[:limit + 1]
    clause = max(head.rfind(", "), head.rfind("; "), head.rfind(" - "), head.rfind(" \u2014 "), head.rfind(": "))
    space = head.rfind(" ")
    cut = head[:clause] if clause >= limit * 0.3 else head[:space] if space > 0 else t[:limit]
    if cut.count("(") > cut.count(")") and cut.rfind("(") >= limit * 0.3:   # not inside a bracket
        cut = cut[:cut.rfind("(")]
    if cut.count('"') % 2 and cut.rfind('"') >= limit * 0.15:                  # nor inside a quotation
        cut = cut[:cut.rfind('"')]
    cut = cut.rstrip(" ,;:-\u2014")
    for _ in range(3):                                   # not on a word that opens a thought still unfinished
        last = re.search(r"([A-Za-z']+)$", cut)
        if last and last.group(1).lower() in _OPEN_END and " " in cut[:last.start()].strip() + " ":
            cut = cut[:last.start()].rstrip(" ,;:-\u2014")
        else:
            break
    return cut + "\u2026"


# A thought that says nothing to a reader: thanks, praise, or "X is being joined". It is skipped for the next thought that
# names a subject or a job; a text with no other keeps its first.
_EMPTY = re.compile(
    r"^(?:thank(?:s| you)\b|new information only\b|(?:very |really |so )?(?:good|great|excellent|outstanding|perfect|nice|fine|clear|right|exactly|"
    r"well done)\b|accepted\b|received\b|noted\b|understood\b|ok(?:ay)?\b|yes\b|agreed\b|go on\b|"
    r"(?:a change|changes?|[^.]{0,60}?)\s*(?:is|are) (?:being )?joined\b|[^.]{0,60}?\b(?:is|are) in the round\b|"
    r"[^.]{0,60}?\bgo(?:es)? into the (?:next )?round\b|[^.]{0,60}?\b(?:is|are) in its check\b)", re.I)
# A signature and nothing else: a name with a numeral, "name -> name", a name with its agent in brackets, "X reporting in".
_SIGNATURE = re.compile(
    r"^(?=.*(?:\b[IVXLC]{1,5}\b|→|->|\u2014|\(|reporting in|\bhere\b|\bback\b|new information))[\w-]+(?: [IVXLC]+)?(?:\s*(?:→|->|\u2014|-)\s*[\w-]+(?: [IVXLC]+)?)?(?:\s*\((?:agent )?[^)]*\))?"
    r"(?: (?:reporting in|here|back|new information only))?[.:]?$", re.I)
_ROMAN = re.compile(r"^(?:[A-Z][\w-]+\s*[\u2014-]\s*)?[A-Z][\w-]+ [IVXLC]{1,5}\s*[\u2014:.-]\s+")   # a name and a numeral before a dash
_ARROW = re.compile(r"^[\w-]+\s*(?:→|->)\s*[\w-]+\s*[:,.\u2014-]\s+")
_FILLER = frozenset({"and", "the", "for", "with", "main", "branch", "commit", "read", "handoff", "hash", "on", "in"})
_GO_ON = re.compile(r"^go on\s*[:,]\s*", re.I)


def _thoughts(t: str, names: frozenset[str]) -> list[str]:
    out = []
    for _ in range(8):
        if not t:
            break
        end = _sentence_end(t, 3)
        out.append(t[:end].strip())
        t = t[end:].strip()
    return [x for x in out if x]


# The same words have the same title: lists of hundreds of lines are asked for every few seconds, and working out their
# titles held the console up for a second and more. Kept by the words' own number, never the words themselves.
_KEPT: dict[tuple[object, ...], str] = {}
_KEPT_MOST = 8192


def line_title(text: object, headline: object = None, limit: int = LIMIT, names: frozenset[str] = frozenset(),
               commits: dict[str, str] | None = None, owed_here: bool = False) -> str:
    """The title of a line (see _line_title), worked out once for the same words."""
    words, head = str(text or ""), str(headline or "")
    if commits and _HEX_RE.search(words):
        return _line_title(words, head, limit, names, commits, owed_here)     # it can be the title of a commit
    key = (hashlib.blake2b(f"{len(head)} {head}{words}".encode("utf8", "surrogatepass"), digest_size=16).digest(),
           limit, names, owed_here, _seat_names())
    title = _KEPT.get(key)
    if title is None:
        title = _line_title(words, head, limit, names, None, owed_here)
        if len(_KEPT) >= _KEPT_MOST:
            _KEPT.clear()
        _KEPT[key] = title
    return title


def _line_title(text: object, headline: object = None, limit: int = LIMIT, names: frozenset[str] = frozenset(),
                commits: dict[str, str] | None = None, owed_here: bool = False) -> str:
    """The title of a line: the headline where one was written, else the first thought of the text that names a
    subject or a job. `names` are the lower-case names of the people in the talk (a "Name:" in front of the
    words is taken off for them whatever follows). `commits` gives the own title of a commit by its hash, for a
    thought that begins with one: that title is the line then."""
    said = _clean(str(headline or ""))
    if said:
        return _cut(said.rstrip(".:;,").strip(), limit)
    plain = _clean(str(text or ""))
    unlabelled, sign = _labels(plain, names, owed_here)
    if sign and not unlabelled:
        return _cut(sign, limit)
    labelled = unlabelled != plain
    plain = unlabelled
    whole = _strip_front(plain, names)
    stripped = whole != plain or labelled
    if not whole:
        whole, stripped = plain, False
    if whole[:1] in _OPEN_QUOTE:
        whole = whole[1:].lstrip()
    thoughts = _thoughts(whole, names)
    if not thoughts:
        return ""
    chosen = ""
    for i, th in enumerate(thoughts):
        raw = th
        if m := _COMMIT_SUBJECT.match(raw):            # a hash begins it: its own title, or the thought is no title
            own = (commits or {}).get(re.split(r"[,\s]+", m.group(1))[0].lstrip("#").lower())
            if own:
                return _cut(own.strip().rstrip(".:;,"), limit)
            continue
        th = _GO_ON.sub("", _ARROW.sub("", _strip_front(raw, names) if i else raw)).strip()
        changed = th != raw
        if _SIGNATURE.match(th) and len(th) < 45:
            continue
        if _WHO_ON_MAILS.match(th):
            continue
        if _HEX_RE.search(th) and len([w for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", _plain_ids(_HEX_RE.sub(" ", th) if False else th)) if w.lower() not in _FILLER]) < 3:   # a few words about a hash say nothing
            continue
        if i + 1 < len(thoughts) and len([w for w in re.findall(r"[A-Za-z][A-Za-z'-]{2,}", th) if w.lower() not in _FILLER]) < 2 and th[:1] in "([":   # a bracket and one word say nothing
            continue
        if len(th) < SHORTEST and i + 1 < len(thoughts):   # too short to be a title alone: with the next one
            th = th.rstrip(".:;,") + ". " + _strip_front(thoughts[i + 1], names)
        if th and not _EMPTY.match(th):
            chosen, stripped = th, stripped or i > 0 or changed
            break
    if not chosen:                                     # nothing names a subject: the first thought, as it is
        first = thoughts[0]
        if m := _COMMIT_SUBJECT.match(first):
            first = ("Changes " if re.search(r",|\band\b", m.group(1)) else "A change ") + first[m.end():]
            stripped = True
        chosen = first
    chosen = _POINT.sub(r"Point \1 ", chosen)
    first = chosen.strip().rstrip(".:;,").strip()      # a question or an exclamation keeps its mark
    shown = _plain_ids(_sentence_case_caps(first)) or first
    stripped = stripped or shown != first
    first = shown
    first = _cut(first, max(30, limit - len(sign) - 2) if sign else limit)
    first = _no_open_end(first)
    first = first[:1].upper() + first[1:] if first and (stripped or sign) else first
    return f"{sign}: {first}" if sign and first else sign or first
