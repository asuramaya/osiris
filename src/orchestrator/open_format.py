"""The open format: decisions, evidence and promises as plain, versioned text files.

A file is JSON Lines. Line 1 is the header, the last line is the end marker, and every line
between is one record: an object, one assertion of it (the whole history, superseded rows
too), or one link. Every line carries `h`, the sha256 of the line without `h`; the end marker
carries the count and a sha256 over all the line hashes, so a cut, edited or damaged file is
refused before a single row is written. A person can read it; another tool can write it.

The logical layer is Seshat's small core: every object line carries `record`, one of
project, agent, decision, promise or evidence, next to `native_type` (what it really was),
so folding several types into one loses nothing. All assertion names are kept.

What never leaves: vault, seat tokens and soul content (names and types are refused outright),
mail bodies (the Message type is not exportable). Text that looks private (keys, emails, home
paths, names of people) is flagged, and the export REFUSES until the caller chooses per kind:
keep, redact or drop.

Import is all-or-nothing on validation, then goes through the Actions waist, in dependency
order, and is safe to run twice. It never merges: a Person already held under another id stays
apart. Imported text is stored as data and never interpreted.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import uuid
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import asyncpg

from src.actions.core import Actions

FORMAT = "osiris-open-format"
VERSION = 1

# What a record becomes in Seshat's small core. A type not listed is not exported by default.
RECORD_OF: dict[str, str] = {
    "SoftwareProject": "project",
    "Agent": "agent",
    "Decision": "decision",
    "Thread": "promise",
    "Reference": "evidence",
    "Commit": "evidence",
    "Artifact": "evidence",
    "Evaluation": "evidence",
    "Person": "person",
}
# The notes every install ships with (the product's own documentation, written by the seed step
# under this actor). They are not your records: leaving them out keeps a first export small
# and free of the example passwords in the install pages, and an import never needs them.
SHIPPED_ACTOR = "ref:osiris"


def _not_shipped(alias: str) -> str:
    return (f"({alias}.type<>'Reference' OR NOT EXISTS (SELECT 1 FROM object_events se "
            f"WHERE se.object_id={alias}.id AND se.event_type='create' "
            f"AND se.actor='{SHIPPED_ACTOR}'))")


DEFAULT_TYPES = ("SoftwareProject", "Agent", "Decision", "Thread", "Reference", "Commit")

# Only these are written or read. Anything else in a file is skipped and counted, never trusted.
IMPORT_TYPES = frozenset(RECORD_OF) | {"Practice"}
# Links that GIVE authority are cut on purpose: governs, holds, managed_by, ruled_by,
# succeeds_seat, succeeded_from, acknowledges. A file may say who wrote what, never who rules,
# who holds a seat, or who has acknowledged a handoff; those are earned here, not read.
LINK_TYPES = frozenset({
    "in_repo", "works_in", "authored_by", "supersedes", "closed_by", "owned_by", "grounded_by",
    "answers", "decided_in", "cites", "resolved_by", "implements", "narrows", "committed_by",
    "mentions", "noted_in", "in_thread", "recorded_by", "follows"})
ASSERTION_NAMES = frozenset({
    "summary", "kind", "rationale", "protocol", "source_model", "is_handoff", "supersedes",
    "superseded_by", "superseded_because", "retracted", "retracted_because", "unlinked_because",
    "unlinked_because_kind", "project", "legacy_task_ref", "status", "stale_after", "owner",
    "resolved_in", "resolved_because", "resolved_artifact", "hygiene_stage", "arc", "severity",
    "corrected_summary", "corrected_because", "reclassified_because", "files_touched", "branch",
    "deferred_until", "deferred_because", "due", "asked_by", "admitted_by", "admitted_because",
    "body", "name", "vendor", "topic", "date", "source_url", "caveats", "grounds", "handle",
    "description", "remote_url", "authored_date", "subject", "change_type", "scope",
    "genesis", "patronym", "note", "grade", "locator", "excerpt", "native_type"})
# An Agent arrives only as the name of who wrote something: handle and model, nothing that
# reads as a seat, a generation, a retirement or a succession.
AGENT_NAMES = frozenset({"name", "handle", "source_model", "patronym"})
# What an imported row may be called as-is. Every other name is stored as claimed_<name>, so
# no local reader of kind, status, owner, project, is_handoff and the like ever sees it: an
# imported ruling is not a ruling, an imported open promise is not in Needs you.
DISPLAY_NAMES = frozenset({
    "summary", "rationale", "body", "name", "subject", "caveats", "topic", "vendor", "date",
    "source_url", "description", "handle", "source_model", "patronym", "authored_date",
    "change_type", "scope", "corrected_summary", "excerpt", "locator"})
CLAIMED = "claimed_"
NAME_FAMILIES = re.compile(r"^(addendum|note):[0-9a-f]{6,16}$")
IMPORTED_CLASS = "imported"
IMPORTED_CONFIDENCE_CAP = 0.5


def name_allowed(name: str, native_type: str | None = None) -> bool:
    base = name.removeprefix(CLAIMED)
    if native_type == "Agent":
        return base in AGENT_NAMES
    return base in ASSERTION_NAMES or bool(NAME_FAMILIES.match(base))


def stored_name(name: str) -> str:
    """The name an imported row is stored under."""
    return name if name in DISPLAY_NAMES or name.startswith(CLAIMED) else CLAIMED + name


# Never exported, whatever the caller asks: by type and by assertion name.
NEVER_TYPES = re.compile(r"vault|token|soul|secret|credential|password|^message$|^type$", re.I)
NEVER_NAMES = re.compile(
    r"vault|token|soul|secret|credential|passw(or)?d|api_?key|private_?key|\bbody_of_mail\b", re.I)

# What the scan looks for, per kind. Kinds are what the caller chooses about.
SCANS: dict[str, re.Pattern[str]] = {
    "key": re.compile(
        r"sk-[A-Za-z0-9_-]{16,}|(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16}"
        r"|gh[pousr]_[A-Za-z0-9]{20,}|xox[abp]-[A-Za-z0-9-]{10,}|AIza[0-9A-Za-z_-]{30,}"
        r"|glpat-[A-Za-z0-9_-]{16,}|npm_[A-Za-z0-9]{30,}"
        r"|-----BEGIN [A-Z ]*(?:PRIVATE KEY|CERTIFICATE|PGP)[A-Z ]*-----"
        r"|ssh-(?:rsa|ed25519|dss) AAAA[A-Za-z0-9+/=]{40,}"
        r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{5,}"
        r"|(?i:bearer\s+[A-Za-z0-9._~+/=-]{20,})"
        r"|(?i:(?:api[_-]?key|secret|token|passw(?:or)?d)['\"]?\s*[:=]\s*['\"]?"
        r"[A-Za-z0-9_\-/+=.]{12,})"
        r"|(?i:passw(?:or)?d\s+(?:is|was|=)\s+\S{6,})"),
    "url_password": re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^/\s:@]+:[^/\s@]+@"),
    "email": re.compile(
        r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
        r"|[A-Za-z0-9._%+-]+\s*(?:\[at\]|\(at\)|%40)\s*[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*"
        r"\.[A-Za-z]{2,}"
        r"|(?i:\b[a-z0-9._-]+ at [a-z0-9-]+(?: dot [a-z0-9-]+)+\b)"),
    "phone": re.compile(r"(?<![\w+])\+\d{1,3}[\s.-]?\(?\d{1,4}\)?(?:[\s.-]?\d{2,4}){2,4}\b"),
    "home_path": re.compile(r"(?:/home|/Users)/[^/\s\"']+|C:\\Users\\[^\\\s\"']+"),
}
# Taken out before the patterns look again, so text cut by a line break (with the indentation
# around it) or hidden by an invisible character is read as one piece. A plain space inside a
# line is never taken out: two sentences are not one address.
_CUT = re.compile(r"[\u200b\u200c\u200d\u2060\ufeff]+|[ \t]*\r?\n[ \t]*")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")
_B64 = re.compile(r"[A-Za-z0-9+/_-]{24,}={0,2}")
def _join(v: str) -> tuple[str, list[int]]:
    """v with line breaks and invisible characters taken out, and for each character of the
    result the index it had in v."""
    out: list[str] = []
    back: list[int] = []
    at = 0
    for m in _CUT.finditer(v):
        out.append(v[at:m.start()])
        back += range(at, m.start())
        at = m.end()
    out.append(v[at:])
    back += range(at, len(v))
    return "".join(out), back


# What the scan cannot see. Written into the file's end marker so nobody trusts it more than it
# deserves: it looks for shapes, and a private thing in an ordinary shape has none.
SCAN_BLIND = (
    "names of people written in ordinary sentences, unless the person is stored as a Person "
    "record here",
    "street addresses, account and identity numbers, phone numbers without a leading plus",
    "private facts in ordinary words (health, money, plans, relationships, nicknames)",
    "secrets of a shape the scan does not know, and long random strings with no label",
    "anything encoded other than base64 (hex, compression, ciphers), or split across records",
    "personal details in what a link points to, or in files and pictures the file only names",
)
CHOICES = ("keep", "redact", "drop")
MAX_LINE = 4_000_000  # one record this big is not a record; refuse before parsing


class FormatError(ValueError):
    """A file that cannot be read: damaged, cut, edited, wrong format or a newer version."""


class PrivacyRefusal(ValueError):
    """The export found likely private content and the caller has not chosen what to do."""

    def __init__(self, found: dict[str, int]) -> None:
        self.found = found
        parts = ", ".join(f"{k}: {n}" for k, n in sorted(found.items()))
        super().__init__(
            f"likely private content found ({parts}). Choose per kind: keep, redact or drop "
            f"(for example --privacy email=redact). Nothing was written.")


def _canon(obj: dict[str, Any]) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _line_hash(obj: dict[str, Any]) -> str:
    body = {k: v for k, v in obj.items() if k != "h"}
    return hashlib.sha256(_canon(body).encode()).hexdigest()


def _seal(obj: dict[str, Any]) -> dict[str, Any]:
    obj["h"] = _line_hash(obj)
    return obj


def _iso(dt: datetime | None) -> str | None:
    return None if dt is None else dt.astimezone(UTC).isoformat()


def _when(text: str | None) -> datetime | None:
    return None if text is None else datetime.fromisoformat(text)


# ── the scan ──────────────────────────────────────────────────────────────────

@dataclass
class _Scanner:
    names: list[str]  # canonical names of Person objects, matched as whole words
    choices: dict[str, str]
    found: dict[str, int] = field(default_factory=dict)
    dropped: int = 0
    dropped_ids: set[uuid.UUID] = field(default_factory=set)
    _people: re.Pattern[str] | None = None

    def __post_init__(self) -> None:
        names = [n for n in self.names if len(n) >= 4]
        if names:
            self._people = re.compile(
                r"(?<!\w)(?:" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
                + r")(?!\w)", re.I)

    def _patterns(self) -> Iterable[tuple[str, re.Pattern[str]]]:
        yield from SCANS.items()
        if self._people is not None:
            yield "person_name", self._people

    def text(self, v: str) -> tuple[str, bool]:
        """One string: (the text to write, whether to drop its record). Counts what it finds;
        redaction replaces only the span that was found, in the original text."""
        hits: list[tuple[int, int, str]] = []  # (start, end, kind) in the original
        for kind, pat in self._patterns():
            hits += [(m.start(), m.end(), kind) for m in pat.finditer(v)]
        raw = list(hits)
        # the same patterns over the text with line breaks and invisible characters taken out:
        # finds an address or key that one of them cut in two. Only a find that really spans such
        # a cut counts, and one the plain pass already found is not counted twice.
        joined, back = _join(v)
        if len(joined) != len(v):
            for kind in ("key", "email", "url_password", "phone"):
                for m in SCANS[kind].finditer(joined):
                    start, end = back[m.start()], back[m.end() - 1] + 1
                    if v[start:end] == joined[m.start():m.end()]:
                        continue  # no cut inside it: the plain pass has it
                    if any(k == kind and s < end and start < e for s, e, k in raw):
                        continue
                    hits.append((start, end, kind))
        # card numbers: thirteen to nineteen digits that pass the Luhn check
        for m in _CARD.finditer(v):
            digits = [int(c) for c in m.group(0) if c.isdigit()]
            if 13 <= len(digits) <= 19 and sum(
                    (d * 2 - 9 if d * 2 > 9 else d * 2) if i % 2 else d
                    for i, d in enumerate(reversed(digits))) % 10 == 0:
                hits.append((m.start(), m.start() + len(m.group(0).rstrip(" -")), "number"))
        # base64 hiding any of the above: the token is the span
        for m in _B64.finditer(v):
            tok = m.group(0)
            try:
                text = base64.b64decode(tok + "=" * (-len(tok) % 4), altchars=b"-_",
                                        validate=True).decode("utf-8")
            except ValueError:
                continue
            if any(SCANS[k].search(text) for k in ("key", "email", "url_password", "home_path")):
                hits.append((m.start(), m.end(), "encoded"))
        drop = False
        cuts: list[tuple[int, int, str]] = []
        for start, end, kind in hits:
            self.found[kind] = self.found.get(kind, 0) + 1
            choice = self.choices.get(kind)
            if choice == "drop":
                drop = True
            elif choice == "redact":
                cuts.append((start, end, kind))
        if cuts:
            out, at = [], 0
            for start, end, kind in sorted(cuts):
                if start < at:
                    continue  # inside a span already redacted
                out += [v[at:start], f"[redacted:{kind}]"]
                at = end
            v = "".join(out) + v[at:]
        return v, drop

    def value(self, v: Any) -> tuple[Any, bool]:
        """(the value to write, whether to drop the whole assertion). Scans every string,
        dict keys included."""
        if isinstance(v, str):
            return self.text(v)
        if isinstance(v, list):
            out = []
            drop = False
            for x in v:
                y, d = self.value(x)
                out.append(y)
                drop = drop or d
            return out, drop
        if isinstance(v, dict):
            res: dict[str, Any] = {}
            drop = False
            for k, x in v.items():
                y, d = self.value(x)
                k2, dk = self.text(str(k))
                if k2 in res:
                    k2 = f"{k2}~{len(res)}"
                res[k2] = y
                drop = drop or d or dk
            return res, drop
        return v, False

    def unresolved(self) -> dict[str, int]:
        return {k: n for k, n in self.found.items() if self.choices.get(k) not in CHOICES}


def parse_choices(items: Iterable[str]) -> dict[str, str]:
    """`email=redact` words into a mapping. Anything else is refused with a clear message."""
    out: dict[str, str] = {}
    for it in items:
        kind, _, choice = it.partition("=")
        if choice not in CHOICES or not kind:
            raise ValueError(f"privacy choice {it!r} must look like kind=keep|redact|drop")
        out[kind] = choice
    return out


# ── export ────────────────────────────────────────────────────────────────────

def _renamed(scan: _Scanner, text: str, oid: uuid.UUID) -> tuple[str, bool]:
    """A canonical that had something redacted keeps its id's first eight characters, so two
    redacted names never collide and every link (which names ids) still lands."""
    new, drop = scan.text(text)
    return (new if new == text else f"{new}~{str(oid)[:8]}"), drop


class _Out:
    """Lines go to a temp file as they are made, hashed as they go; nothing at the real path
    until the scan is clean and the end marker is written."""

    def __init__(self, path: Path, *, overwrite: bool = False) -> None:
        if path.exists() and not overwrite:
            raise ValueError(f"{path.name} already exists; choose another name or say to "
                             f"overwrite it. Nothing was written.")
        self.final = path
        self.tmp = path.with_name(path.name + ".part")
        try:  # owner-only from the first byte: the part holds unredacted text until it is clean
            fd = os.open(self.tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError as e:
            raise ValueError(f"{self.tmp.name} exists: another export is writing, or one "
                             f"stopped; remove it and run again") from e
        self.fh = os.fdopen(fd, "w", encoding="utf-8")
        self.sha = hashlib.sha256()
        self.count = 0
        self.kinds: dict[str, int] = {}

    def put(self, obj: dict[str, Any]) -> None:
        _seal(obj)
        self.fh.write(_canon(obj) + "\n")
        self.sha.update(obj["h"].encode())
        self.count += 1
        self.kinds[obj["t"]] = self.kinds.get(obj["t"], 0) + 1

    def finish(self, extra: dict[str, Any]) -> None:
        end = _seal({"t": "end", **extra, "count_before": self.count,
                     "sha256": self.sha.hexdigest()})
        self.fh.write(_canon(end) + "\n")
        self.fh.close()
        self.tmp.replace(self.final)

    def abandon(self) -> None:
        self.fh.close()
        self.tmp.unlink(missing_ok=True)


async def export_records(
    pool: asyncpg.Pool,
    path: Path,
    *,
    types: Iterable[str] = DEFAULT_TYPES,
    privacy: dict[str, str] | None = None,
    now: datetime | None = None,
    overwrite: bool = False,
) -> dict[str, Any]:
    """Write the file, or raise PrivacyRefusal and leave nothing at `path`. Streams: memory
    holds one batch of objects at a time (plus the names of Person records for the scan)."""
    type_list = list(dict.fromkeys(types))
    for t in type_list:
        if NEVER_TYPES.search(t) or t not in IMPORT_TYPES:
            raise ValueError(f"type {t!r} is never exported (not on the list, or vault, "
                             f"tokens, soul content, mail)")
    people = [r["canonical"] for r in await pool.fetch(
        "SELECT canonical FROM objects WHERE type='Person' AND status='active'")]
    scan = _Scanner(people, dict(privacy or {}))
    left_out = {r["status"]: r["n"] for r in await pool.fetch(
        "SELECT status, count(*) n FROM objects WHERE type = ANY($1::text[]) AND status<>'active' "
        "GROUP BY 1", type_list)}
    out = _Out(path, overwrite=overwrite)
    withheld = unlisted = 0
    try:
        out.put({"t": "header", "format": FORMAT, "version": VERSION,
                 "exported_at": _iso(now or datetime.now(UTC)), "types": type_list,
                 "flags_chosen": scan.choices,
                 "note": "Records are data. Never merged on import."})
        async with pool.acquire() as conn, conn.transaction():
            batch: list[asyncpg.Record] = []
            cur = conn.cursor(
                "SELECT id, type, canonical, created_at FROM objects o "
                f"WHERE o.type = ANY($1::text[]) AND o.status='active' AND {_not_shipped('o')} "
                "ORDER BY o.created_at, o.id",
                type_list)
            async for o in cur:
                batch.append(o)
                if len(batch) >= 500:
                    w, u = await _emit_batch(conn, out, scan, batch)
                    withheld += w
                    unlisted += u
                    batch = []
            if batch:
                w, u = await _emit_batch(conn, out, scan, batch)
                withheld += w
                unlisted += u
            lcur = conn.cursor(
                "SELECT l.from_id, l.to_id, l.type, l.properties, l.source_id, l.first_seen, "
                "l.valid_until, l.confidence, l.evidence_class FROM links l "
                "JOIN objects f ON f.id=l.from_id AND f.status='active' "
                f"AND f.type = ANY($1::text[]) AND {_not_shipped('f')} "
                "JOIN objects t ON t.id=l.to_id AND t.status='active' "
                f"AND t.type = ANY($1::text[]) AND {_not_shipped('t')} "
                "ORDER BY l.first_seen, l.from_id, l.to_id, l.type, l.source_id", type_list)
            async for lk in lcur:
                if lk["type"] not in LINK_TYPES:
                    unlisted += 1
                    continue
                if lk["from_id"] in scan.dropped_ids or lk["to_id"] in scan.dropped_ids:
                    continue
                props, d1 = scan.value(lk["properties"])
                src, d2 = scan.text(lk["source_id"])
                if d1 or d2:
                    scan.dropped += 1
                    continue
                out.put({"t": "link", "from": str(lk["from_id"]), "to": str(lk["to_id"]),
                         "type": lk["type"], "properties": props, "source": src,
                         "first_seen": _iso(lk["first_seen"]),
                         "valid_until": _iso(lk["valid_until"]),
                         "confidence": round(float(lk["confidence"]), 4),
                         "grade": lk["evidence_class"]})
        unresolved = scan.unresolved()
        if unresolved:
            raise PrivacyRefusal(unresolved)
        counts = {k: out.kinds.get(k, 0) for k in ("object", "assertion", "link")}
        report = {"found": dict(scan.found), "dropped": scan.dropped, "withheld": withheld,
                  "unlisted": unlisted, "left_out_not_active": left_out,
                  "scan_blind": list(SCAN_BLIND)}
        out.finish(report)
    except BaseException:
        out.abandon()
        raise
    return {**counts, **report}


async def _emit_batch(conn: asyncpg.Connection, out: _Out, scan: _Scanner,
                      objs: list[asyncpg.Record]) -> tuple[int, int]:
    withheld = unlisted = 0
    kept: dict[uuid.UUID, str] = {}
    types_of = {o["id"]: o["type"] for o in objs}
    objs = [o for o in objs if not o["canonical"].startswith("file-import:")]
    for o in objs:
        canon, drop = _renamed(scan, o["canonical"], o["id"])
        if drop:
            scan.dropped += 1
            scan.dropped_ids.add(o["id"])
            continue
        kept[o["id"]] = canon
        out.put({"t": "object", "id": str(o["id"]), "native_type": o["type"],
                 "record": RECORD_OF.get(o["type"], "other"), "canonical": canon,
                 "created_at": _iso(o["created_at"])})
    rows = await conn.fetch(
        "SELECT id, object_id, name, value, source_id, observed_at, confidence, evidence_class,"
        " evidence_uri, evidence_sha256, supersedes, is_current FROM assertions "
        "WHERE object_id = ANY($1::uuid[]) ORDER BY object_id, observed_at, id", list(kept))
    seq: dict[int, int] = {}
    last = None
    for r in rows:
        if r["object_id"] != last:
            seq, last = {}, r["object_id"]
        if r["source_id"] == IMPORTER:
            continue  # the importer's own marks are this graph's, not the record's history
        if NEVER_NAMES.search(r["name"]):
            withheld += 1
            continue
        if not name_allowed(r["name"], types_of[r["object_id"]]):
            unlisted += 1
            continue
        val, d1 = scan.value(r["value"])
        src, d2 = scan.text(r["source_id"])
        uri, d3 = scan.text(r["evidence_uri"]) if r["evidence_uri"] else (None, False)
        if d1 or d2 or d3:
            scan.dropped += 1
            continue
        seq[r["id"]] = len(seq) + 1
        out.put({
            "t": "assertion", "n": seq[r["id"]], "object": str(r["object_id"]),
            "name": r["name"], "value": val, "source": src,
            "observed_at": _iso(r["observed_at"]),
            "confidence": round(float(r["confidence"]), 4), "grade": r["evidence_class"],
            "evidence_uri": uri, "evidence_sha256": r["evidence_sha256"],
            "supersedes": seq.get(r["supersedes"]) if r["supersedes"] is not None else None,
            "current": bool(r["is_current"])})
    return withheld, unlisted


# ── reading and checking a file ───────────────────────────────────────────────

def _iter_checked(path: Path) -> Iterator[dict[str, Any]]:
    """Yield every line parsed and checksummed, one at a time. The end marker is checked last,
    so a caller that has not seen the generator finish has validated nothing: import runs it to
    the end BEFORE it writes anything. Raises FormatError saying what is wrong."""
    try:
        fh = path.open(encoding="utf-8")
    except OSError as e:
        raise FormatError(f"cannot read {path.name}: {e}") from e
    sha = hashlib.sha256()
    n = 0
    end: dict[str, Any] | None = None
    with fh:
        try:
            for i, line in enumerate(fh, 1):
                if not line.strip():
                    continue
                if len(line) > MAX_LINE:
                    raise FormatError(f"line {i} is far too long to be a record")
                if end is not None:
                    raise FormatError("there are lines after the end marker; the file was "
                                      "changed, nothing was imported")
                try:
                    obj = json.loads(line)
                except ValueError as e:
                    raise FormatError(
                        f"line {i} is not valid JSON ({e}); the file is damaged") from e
                if not isinstance(obj, dict) or "t" not in obj:
                    raise FormatError(f"line {i} is not a record; the file is damaged")
                if n == 0:
                    if obj.get("t") != "header" or obj.get("format") != FORMAT:
                        raise FormatError(f"this is not an {FORMAT} file")
                    ver = obj.get("version")
                    if not isinstance(ver, int) or ver > VERSION:
                        raise FormatError(
                            f"this file is version {ver}, newer than the {VERSION} this tool "
                            f"reads; update the tool, nothing was imported")
                if obj.get("h") != _line_hash(obj):
                    raise FormatError(f"line {i} does not match its checksum; the file was "
                                      f"changed or damaged, nothing was imported")
                n += 1
                if obj["t"] == "end":
                    end = obj
                    continue
                sha.update(obj["h"].encode())
                yield obj
        except UnicodeDecodeError as e:
            raise FormatError(f"the file is not text ({e}); it is damaged") from e
    if end is None:
        raise FormatError("the file has no end marker; it was cut short, nothing was imported")
    if end.get("count_before") != n - 1:
        raise FormatError(f"the end marker counts {end.get('count_before')} lines but {n - 1} "
                          f"are there; a line was removed or added, nothing was imported")
    if end.get("sha256") != sha.hexdigest():
        raise FormatError("the whole-file checksum does not match; nothing was imported")


def file_origin(path: Path) -> str:
    """A short, stable name for a file: the first 12 of its whole-file checksum. Validates."""
    last = ""
    for _ in _iter_checked(path):
        pass
    with path.open("rb") as fh:  # the end marker is the last line; read only the tail
        fh.seek(0, 2)
        fh.seek(max(0, fh.tell() - 4096))
        last = json.loads(fh.read().decode().strip().splitlines()[-1])["sha256"]
    return str(last)[:12]


# ── import ────────────────────────────────────────────────────────────────────

def imported_source(origin: str, source: str, grade: str | None, confidence: float) -> str:
    """What a claim from a file is stored as. The claimed author, grade and confidence stay
    readable, and the prefix says it came from a file, so it can never read as a local ruling."""
    return f"imported({origin})/{source}#{grade or '-'}@{confidence:g}"


def claimed(source_id: str) -> tuple[str, str | None, float] | None:
    """Undo `imported_source`: (claimed source, claimed grade, claimed confidence), or None."""
    m = re.fullmatch(r"imported\([0-9a-f]{12}\)/(.*)#([^#@]*)@([0-9.e+-]+)", source_id, re.S)
    if m is None:
        return None
    return m[1], (None if m[2] == "-" else m[2]), float(m[3])


IMPORTER = "import:open-format"
AUTHOR_CHARS = 80


def one_line(text: str) -> str:
    """The printable words of a text from a file, on one line: with its own line breaks it
    could draw a heading and pass for a part of the answer around it."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


async def imported_marks(
    pool: asyncpg.Pool, ids: Iterable[uuid.UUID | str],
) -> dict[str, dict[str, Any]]:
    """For a list of object ids, which came from a file and who the file CLAIMS wrote them.
    One query for the whole list. Absent from the answer = a record of this graph's own.
    The label readers print: `from a file, claimed by <claimed_by>`."""
    wanted = [uuid.UUID(str(i)) for i in ids]
    if not wanted:
        return {}
    rows = await pool.fetch(
        "SELECT f.object_id, f.value #>> '{}' AS file, s.source_id AS written, "
        "       k.value #>> '{}' AS kind "
        "FROM current_assertions f "
        "LEFT JOIN current_assertions s ON s.object_id=f.object_id AND s.name='summary' "
        "LEFT JOIN current_assertions k ON k.object_id=f.object_id AND k.name='claimed_kind' "
        "WHERE f.name='imported_from' AND f.object_id = ANY($1::uuid[])", wanted)
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        c = claimed(r["written"]) if r["written"] else None
        out[str(r["object_id"])] = {
            "file": r["file"], "claimed_by": one_line(c[0])[:AUTHOR_CHARS] if c else None,
            "claimed_kind": one_line(r["kind"])[:AUTHOR_CHARS] if r["kind"] else r["kind"]}
    return out


def label(mark: dict[str, Any]) -> str:
    return f"from a file, claimed by {mark.get('claimed_by') or 'someone unnamed'}"


async def count_imported(pool: asyncpg.Pool) -> int:
    """How many records came in from files (the sum the importer keeps on each file's own
    record; a few rows, never a scan of the graph)."""
    n = await pool.fetchval(
        "SELECT COALESCE(sum((a.value #>> '{}')::int), 0) FROM objects o "
        "JOIN current_assertions a ON a.object_id=o.id AND a.name='records_imported' "
        "WHERE o.type='Reference' AND o.canonical LIKE 'file-import:%'")
    return int(n or 0)


@dataclass
class ImportReport:
    created_objects: int = 0
    present_objects: int = 0
    kept_apart: int = 0
    left_alone: int = 0
    refused: int = 0
    without_project: int = 0
    # a project of the file whose name another record holds here -> how many of the file's
    # records lost their place because of it
    projects_apart: dict[str, int] = field(default_factory=dict)
    created_assertions: int = 0
    present_assertions: int = 0
    created_links: int = 0
    present_links: int = 0
    skipped: list[str] = field(default_factory=list)
    skipped_count: int = 0

    def changed(self) -> int:
        return self.created_objects + self.created_assertions + self.created_links

    def skip(self, why: str) -> None:
        self.skipped_count += 1
        if len(self.skipped) < 20:
            self.skipped.append(why)


BATCH = 500  # records written per transaction


class _Importer:
    """One import run. The file is read once, line by line; records are written in batches
    (500 objects with their facts, 500 links) through the Actions waist, so a hundred thousand
    records cost a few hundred transactions, not a few million."""

    def __init__(self, pool: asyncpg.Pool, origin: str, actor: str,
                 project: uuid.UUID | None) -> None:
        self.pool, self.origin, self.actor, self.project = pool, origin, actor, project
        self.a = Actions(pool)
        self.rep = ImportReport()
        self.idmap: dict[str, uuid.UUID] = {}
        self.types: dict[str, str] = {}
        self.apart: set[str] = set()
        self.apart_projects: dict[str, str] = {}
        self.filing: list[uuid.UUID] = []
        self.objs: list[dict[str, Any]] = []
        self.facts: dict[str, list[dict[str, Any]]] = {}
        self.links: list[dict[str, Any]] = []

    async def objects(self) -> None:
        rows, self.objs = self.objs, []
        if not rows:
            return
        rep = self.rep
        ids = [uuid.UUID(r["id"]) for r in rows]
        here = {str(r["id"]): r for r in await self.pool.fetch(
            "SELECT id, type, canonical FROM objects WHERE id = ANY($1::uuid[])", ids)}
        ours = {str(r["object_id"]) for r in await self.pool.fetch(
            "SELECT object_id FROM object_events WHERE object_id = ANY($1::uuid[]) "
            "AND event_type='create' AND payload->>'imported_from'=$2", ids, self.origin)}
        holders = {(r["type"], r["canonical"]) for r in await self.pool.fetch(
            "SELECT type, canonical FROM objects WHERE (type, canonical) IN "
            "(SELECT * FROM unnest($1::text[], $2::text[]))",
            [str(r["native_type"]) for r in rows], [str(r["canonical"]) for r in rows])}
        fresh: list[tuple[uuid.UUID, str, str, datetime]] = []
        taken: set[tuple[str, str]] = set()
        for row in rows:
            typ, canon = str(row["native_type"]), str(row["canonical"])
            if typ not in IMPORT_TYPES or NEVER_TYPES.search(typ):
                rep.skip(f"object of type {typ!r}: not an importable type")
                self.apart.add(row["id"])
                continue
            if row["id"] in here:
                h = here[row["id"]]
                if (h["type"], h["canonical"]) != (typ, canon):
                    rep.refused += 1
                    rep.skip(f"{typ} {canon!r}: that id is here as a different record")
                    self.apart.add(row["id"])
                elif row["id"] not in ours:
                    # already here for another reason: nothing from a file is written onto it
                    rep.left_alone += 1
                    rep.skip(f"{typ} {canon!r}: already here, left alone")
                    self.apart.add(row["id"])
                else:
                    rep.present_objects += 1
                    self._take(row, typ)
            elif (typ, canon) in holders or (typ, canon) in taken:
                # someone else holds that name here. Never merge: the two stay apart.
                rep.kept_apart += 1
                self.apart.add(row["id"])
                if typ == "SoftwareProject":
                    self.apart_projects[row["id"]] = canon.removeprefix("repo:")
                rep.skip(f"{typ} {canon!r}: a different record already holds the name")
            else:
                taken.add((typ, canon))
                fresh.append((uuid.UUID(row["id"]), typ, canon,
                              _when(row["created_at"]) or datetime.now(UTC)))
                self._take(row, typ)
        rep.created_objects += await self.a.import_objects(fresh, self.actor, self.origin)
        # the importer's own marks: where it came from, and (threads) a status that is
        # never 'open', which every wall that defaults a missing status would read as open
        for row in rows:
            if row["id"] in self.idmap:
                when0 = _when(row["created_at"]) or datetime.now(UTC)
                mark = [self._fact("imported_from", self.origin, IMPORTER, when0,
                                   IMPORTED_CONFIDENCE_CAP)]
                if self.types[row["id"]] == "Thread":
                    mark.append(self._fact("status", "imported", IMPORTER, when0,
                                           IMPORTED_CONFIDENCE_CAP))
                self.facts.setdefault(row["id"], [])[:0] = mark

    def _take(self, row: dict[str, Any], typ: str) -> None:
        self.idmap[row["id"]] = uuid.UUID(row["id"])
        self.types[row["id"]] = typ
        if typ in ("Decision", "Thread", "Reference", "Commit", "Artifact", "Evaluation"):
            self.filing.append(self.idmap[row["id"]])

    @staticmethod
    def _fact(name: str, value: Any, source: str, when: datetime, conf: float,
              uri: str | None = None, sha: str | None = None) -> dict[str, Any]:
        return {"name": name, "value": value, "source": source, "observed_at": when,
                "confidence": min(conf, IMPORTED_CONFIDENCE_CAP), "evidence_class": IMPORTED_CLASS,
                "evidence_uri": uri, "evidence_sha256": sha}

    def assertion(self, row: dict[str, Any]) -> None:
        if row["object"] not in self.idmap:
            return
        name = str(row["name"])
        if NEVER_NAMES.search(name) or not name_allowed(name, self.types.get(row["object"])):
            self.rep.skip(f"assertion {name!r}: not an importable name")
            return
        conf = float(row["confidence"])
        self.facts.setdefault(row["object"], []).append(self._fact(
            stored_name(name), row["value"],
            imported_source(self.origin, str(row["source"]), row.get("grade"), conf),
            _when(row["observed_at"]) or datetime.now(UTC), conf,
            row.get("evidence_uri"), row.get("evidence_sha256")))

    async def flush_facts(self) -> None:
        pending, self.facts = self.facts, {}
        chunk = [(self.idmap[k], v) for k, v in pending.items() if k in self.idmap]
        for i in range(0, len(chunk), 100):
            made, there = await self.a.import_facts(chunk[i:i + 100], self.actor)
            self.rep.created_assertions += made
            self.rep.present_assertions += there

    def link(self, row: dict[str, Any]) -> None:
        if row["from"] not in self.idmap or row["to"] not in self.idmap:
            if row["type"] == "in_repo" and row["to"] in self.apart_projects:
                name = self.apart_projects[row["to"]]
                self.rep.projects_apart[name] = self.rep.projects_apart.get(name, 0) + 1
            if row["from"] in self.apart or row["to"] in self.apart:
                self.rep.skip(f"link {row['type']}: an end was not imported")
            return
        if row["type"] not in LINK_TYPES:
            self.rep.skip(f"link {row['type']!r}: not an importable link type")
            return
        conf = float(row["confidence"])
        props = row.get("properties")
        self.links.append({
            "from_id": self.idmap[row["from"]], "to_id": self.idmap[row["to"]],
            "type": str(row["type"]), "properties": props if isinstance(props, dict) else {},
            "source": imported_source(self.origin, str(row["source"]), row.get("grade"), conf),
            "first_seen": _when(row["first_seen"]) or datetime.now(UTC),
            "confidence": min(conf, IMPORTED_CONFIDENCE_CAP), "evidence_class": IMPORTED_CLASS,
            "valid_until": _when(row.get("valid_until"))})

    async def flush_links(self) -> None:
        rows, self.links = self.links, []
        if not rows:
            return
        made, there = await self.a.import_links(rows, self.actor)
        self.rep.created_links += made
        self.rep.present_links += there


def _brings_project(path: Path, name: str) -> bool:
    """Does the file itself hold a project of this name?"""
    return any(row["t"] == "object" and row["native_type"] == "SoftwareProject"
               and str(row["canonical"]).removeprefix("repo:") == name
               for row in _iter_checked(path))


async def import_records(
    pool: asyncpg.Pool, path: Path, *, actor: str = IMPORTER, into: str | None = None,
) -> ImportReport:
    """Validate the whole file (streaming), then write through the Actions waist, streaming
    and in batches. Safe to run twice; an interrupted run leaves a part and the next run
    completes it. Everything it writes is marked as imported: the file's claims stay claims."""
    origin = file_origin(path)  # reads the whole file once, writes nothing
    project: uuid.UUID | None = None
    from src.orchestrator.capture import _resolve_repo

    if into is not None:
        project = await _resolve_repo(pool, into)
        # on a new computer the project is not here yet: the file may bring it along
        if project is None and not _brings_project(path, into.removeprefix("repo:")):
            raise FormatError(f"--into {into!r}: no such project here, and the file holds none "
                              "of that name; nothing was imported")
    run = _Importer(pool, origin, actor, project)
    for row in _iter_checked(path):
        kind = row["t"]
        if kind == "object":
            if run.facts:  # the previous batch's facts are complete once a new object starts
                await run.flush_facts()
            run.objs.append(row)
            if len(run.objs) >= BATCH:
                await run.objects()
        elif kind == "assertion":
            if run.objs:
                await run.objects()
            run.assertion(row)
        elif kind == "link":
            if run.objs:
                await run.objects()
            if run.facts:
                await run.flush_facts()
            run.link(row)
            if len(run.links) >= BATCH:
                await run.flush_links()
    if run.objs:
        await run.objects()
    await run.flush_facts()
    await run.flush_links()
    a = run.a
    rep = run.rep
    if into is not None and project is None:
        project = await _resolve_repo(pool, into)
    if project is not None:
        for i in range(0, len(run.filing), BATCH):
            part = run.filing[i:i + BATCH]
            filed = {r["from_id"] for r in await pool.fetch(
                "SELECT from_id FROM links WHERE type='in_repo' AND to_id=$1 AND source_id=$2 "
                "AND from_id = ANY($3::uuid[])", project, IMPORTER, part)}
            now = datetime.now(UTC)  # the time it was filed, not a made-up one
            await a.import_links([{
                "from_id": oid, "to_id": project, "type": "in_repo", "source": IMPORTER,
                "first_seen": now, "confidence": IMPORTED_CONFIDENCE_CAP,
                "evidence_class": IMPORTED_CLASS, "properties": {}}
                for oid in part if oid not in filed], actor)
    if project is None:
        rep.without_project = len(run.filing) - int(await pool.fetchval(
            "SELECT count(DISTINCT from_id) FROM links WHERE type='in_repo' "
            "AND from_id = ANY($1::uuid[])", run.filing) or 0)
    if not run.idmap:
        return rep
    # one record per file, carrying how many records it brought: what orient counts
    fid = await a.create_or_find_object("Reference", f"file-import:{origin}", actor)
    await a.assert_property(fid, "records_imported", len(run.idmap), IMPORTER,
                            datetime.now(UTC), IMPORTED_CONFIDENCE_CAP,
                            evidence_class=IMPORTED_CLASS, actor=actor)
    return rep


def describe(rep: ImportReport) -> list[str]:
    out = [f"objects: {rep.created_objects} new, {rep.present_objects} already there, "
           f"{rep.kept_apart} kept apart, {rep.left_alone} already here and left alone, "
           f"{rep.refused} refused (same id, different record)",
           f"assertions: {rep.created_assertions} new, {rep.present_assertions} already there",
           f"links: {rep.created_links} new, {rep.present_links} already there",
           f"skipped: {rep.skipped_count}",
           f"filed under no project: {rep.without_project}"]
    out += [f"  {s}" for s in rep.skipped]
    if rep.without_project and rep.projects_apart:
        name = max(rep.projects_apart, key=lambda n: rep.projects_apart[n])
        out.append(f"The project {name!r} was here before the file, so its records from the file "
                   "were not put into it and a session there is not shown them. If it is the "
                   "same project, import once more with "
                   f"--into {name}: that files every record of the file there.")
    return out
