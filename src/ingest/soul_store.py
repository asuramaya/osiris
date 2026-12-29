"""The soul store: verbatim ingest plus hash chain (piece 1).

INFINITE RETENTION, deliberately separate from transcript_store.py (see 0050's own
docstring for the full reasoning): that store is a derived, disposable index of per-turn
facts; this one is the durable, byte-exact copy of the transcript itself, so Osiris
remains the record once the source file is gone. Reuses the harness adapters' own
SessionLocator discovery (the ONE parser that already knows where a session lives) but
never their read_turns, since that reparses into TurnRow and throws the raw bytes away.
Piece 1 covers the claude-code harness only (line-oriented JSONL); Crush is SQLite-backed
and needs its own verbatim strategy, out of scope here on purpose.

No semantic filtering: every line is stored exactly as it appears, including
compaction-summary and meta lines. re_materialize() is the acceptance test this piece
stands or falls on: a store that cannot hand a transcript back byte-for-byte is not a
soul store, just another index.

RAW BYTES, NOT TEXT (0052): a real transcript can carry a literal NUL byte (0x00),
measured live, thousands of them across two ordinary sessions, which Postgres
`text`/`varchar` columns cannot hold AT ALL, a hard server limitation, not a query bug.
`soul_lines.raw_line` is `bytea`; every line is read, hashed, stored, and rematerialized
as raw bytes end to end, so nothing here can silently mangle a byte the source file
actually carried. `raw_lines()`/`re_materialize()`/`mining_view()` still hand callers
`str` (decoded utf-8, errors='replace' as a last resort): the text-processing consumers
(session mining, JSON parsing) never need to know the storage layer changed.
"""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import io
import json
import logging
import os
import uuid
from collections.abc import AsyncIterator, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from src.ingest import pieces
from src.ingest.harness import HarnessAdapter
from src.ingest.sessions import _COMPACT_BOUNDARY_MARKERS
from src.ingest.soul_crypto import (
    SoulKeyMissing,
    get_soul_fernet,
    is_encrypted,
    one_key,
    open_line,
    seal_line,
)
from src.ingest.soul_dicts import ensure_dictionaries

_log = logging.getLogger("osiris.soul_store")

_soul_key_missing_warned = False  # process-lifetime, see _warn_soul_key_missing_once


def _warn_soul_key_missing_once(exc: SoulKeyMissing) -> None:
    """THE FIRST KEY MUST COME FROM THE NORMAL CLI: logs ONCE per process, at WARNING,
    never per-call. An ingest loop can call `_encrypt_rows` thousands of times a minute
    on a busy box, and a missing key is one fact, not one log line per row."""
    global _soul_key_missing_warned
    if _soul_key_missing_warned:
        return
    _soul_key_missing_warned = True
    _log.warning(
        "no soul-store encryption key configured: new soul_lines/soul_lines_cold "
        "rows are writing as LEGACY PLAINTEXT until this is fixed: %s", exc)


def _anchor_of(job_dir: str | None) -> str | None:
    """The 8-hex session anchor a `jobs/<sid>` address names, or None for any other shape."""
    tail = (job_dir or "").rstrip("/").rsplit("/", 1)[-1]
    head = tail.split("-")[0]
    return head if len(head) == 8 and all(c in "0123456789abcdef" for c in head) else None


class _LazyFernet:
    """Defers `get_soul_fernet()` until `.decrypt()` is actually called (THE FIRST
    KEY MUST COME FROM THE NORMAL CLI). Several read/verify paths below fetch a
    fernet UNCONDITIONALLY up front but only ever use it on content `is_encrypted()`
    says needs it; on a box with NO key configured at all, every row on a fresh
    install is legacy plaintext and `.decrypt()` is never actually reached, so
    constructing this must never raise `SoulKeyMissing` on its own. Only a REAL
    attempt to decrypt genuinely encrypted content with no key available does."""

    def __init__(self) -> None:
        self._fernet: MultiFernet | None = None

    async def ready(self, raws: Iterable[bytes]) -> None:
        """Open the key in a side thread when one of these lines needs it: unsealing it takes
        seconds, and on the loop nobody else is answered meanwhile."""
        if self._fernet is None and any(is_encrypted(r) for r in raws):
            self._fernet = await asyncio.to_thread(get_soul_fernet)

    def decrypt(self, blob: bytes) -> bytes:
        if self._fernet is None:
            self._fernet = get_soul_fernet()
        result: bytes = self._fernet.decrypt(blob)
        return result


_HARNESS = "claude-code"
_CRUSH_HARNESS = "crush"
_DSH_HARNESS = "dsh"
# (mtime_ns, size, inode) of each DSH session file this process has ingested to its end;
# see backfill_dsh
_DSH_INGESTED: dict[str, tuple[int, int, int]] = {}
_CRUSH_ROW_COLUMNS = (
    "id", "session_id", "role", "parts", "model", "provider",
    "created_at", "updated_at", "finished_at", "is_summary_message",
)

# Default adapters for locating session files, tried in order
_DEFAULT_ADAPTERS: list[HarnessAdapter] | None = None


def _default_adapters() -> list[HarnessAdapter]:
    global _DEFAULT_ADAPTERS
    if _DEFAULT_ADAPTERS is None:
        from src.ingest.harness.claude_jsonl import ClaudeJsonlAdapter
        from src.ingest.harness.crush_sqlite import CrushSqliteAdapter
        from src.ingest.harness.dsh import DshSessionAdapter
        _DEFAULT_ADAPTERS = [
            ClaudeJsonlAdapter(), DshSessionAdapter(), CrushSqliteAdapter(),
        ]
    return _DEFAULT_ADAPTERS


def _path_is_file(path: Path) -> bool:
    """Kept in a sync helper for the blocking-call lint (ASYNC240)."""
    return path.is_file()


def _split_lines(content: bytes) -> list[bytes]:
    """Every COMPLETE line, `\\n`-terminated, NEVER a trailing partial fragment. This
    guards a live-write safety gap: a session can be resumed and actively appended to
    while an ingest is dispatched against it. A session writes one JSON object per
    line, each ending in `\\n`; if `ingest_path` reads mid-write of the LAST line on
    disk, the bytes on disk end WITHOUT that terminating `\\n`. Returning that
    fragment as a "line" would bake a half-written JSON object permanently into the
    hash chain at its own line_idx: `ingest_path` never revisits an index once
    ingested, so a subsequent re-read (once the write actually finishes) could never
    correct it.

    THE FIX IS STRUCTURAL, NOT AN OCCUPANCY CHECK: rather than asking "is a session
    live right now" (racy by construction, since any occupancy read can go stale
    between the check and the write it gated), only ever trust content up to and
    including the LAST complete `\\n`. Whatever trails it, complete or mid-write, this
    function cannot tell and does not need to; it waits for the next sweep, when the
    same bytes (now `\\n`-terminated, if the write finished) are read fresh and become
    the same line_idx's real content. A quiet file loses nothing (its last real line
    already ends in `\\n`); a file being appended to right now loses only the
    not-yet-complete tail, forever safe to re-read later.

    Decodes nothing (0052: no `str.encode` round-trip to silently move an embedded NUL
    byte off its exact position)."""
    if not content:
        return []
    end = content.rfind(b"\n")
    if end == -1:
        return []  # not even one complete line on disk yet
    return pieces.split_lines(content, end)


_STREAM_CHUNK_BYTES = 4 * 1024 * 1024  # read granularity, not a line boundary
_INGEST_BATCH_LINES = 2000  # rows per INSERT + progress checkpoint


def _iter_complete_line_batches(
    source_path: str, batch_lines: int = _INGEST_BATCH_LINES, start_offset: int = 0,
    progress: list[int] | None = None,
) -> Iterator[list[bytes]]:
    """Stream `source_path` in bounded chunks, yielding lists of up to `batch_lines`
    COMPLETE lines each: never holding the whole file, nor the whole split line list,
    in memory at once (measured ~881MB peak RSS ingesting a 307MB session the old
    whole-file way; a long-lived shared process serving on-demand resume ingests
    cannot carry that). Same completeness guarantee as `_split_lines` (never yields a
    trailing, non-`\\n`-terminated fragment; the live-write safety fix applies exactly
    the same way here, just applied across a chunk boundary instead of within one
    `read_bytes()` call), by carrying any partial tail across chunk reads until it either
    completes or the file ends, in which case it's silently dropped rather than yielded.

    Pure generator, no I/O interleaved with a caller's own async work inside the loop
    body: the file handle stays open only for the duration of iteration, a sync
    generator is fine here for the same blocking-call-lint reasoning `_path_is_file`
    already documents (the read is blocking either way).

    `start_offset` begins reading there, which the caller guarantees is the first byte of a line
    (the byte before it is a newline). `progress[0]`, when given, is kept at the file offset just
    after the last complete line read, so a caller that finishes can resume from it."""
    batch: list[bytes] = []
    carry = b""
    read_to = start_offset
    if progress is not None:
        progress[0] = start_offset
    with open(source_path, "rb") as f:
        if start_offset:
            f.seek(start_offset)
        while True:
            chunk = f.read(_STREAM_CHUNK_BYTES)
            if not chunk:
                break
            read_to += len(chunk)
            data = carry + chunk
            end = data.rfind(b"\n")
            if end == -1:
                carry = data  # no complete line in this window yet, keep accumulating
                continue
            complete, carry = data[:end], data[end + 1:]
            if progress is not None:
                progress[0] = read_to - len(carry)
            batch.extend(complete.split(b"\n"))
            while len(batch) >= batch_lines:
                yield batch[:batch_lines]
                batch = batch[batch_lines:]
    if batch:
        yield batch
    # `carry`, if non-empty here, is a trailing unterminated fragment, dropped exactly
    # as `_split_lines` drops it; the next sweep re-reads it once it's `\n`-complete.


# (harness, anchor_sid, source_path) -> (lines ingested, byte offset just after the last of them,
# the file's inode). A growing transcript is 300 to 570 MB on this box, and every tick used to
# read it again from byte 0, counting and discarding the lines already stored: ~0.5 s a session,
# 2 to 3 s a tick for the handful that are active. With this the next tick seeks to where the
# last one stopped. Process-local: after a restart each file is read once from the start.
_RESUME_POINTS: dict[tuple[str, str, str], tuple[int, int, int]] = {}
_RESUME_POINTS_MAX = 4096


def _resume_offset(key: tuple[str, str, str], since: int, source_path: str) -> int:
    """The byte offset to resume from, or 0 (read from the start). Only when the store holds
    exactly the lines this process last ingested for that file, the file is the same inode and
    no shorter than the offset, and the byte before the offset is a newline."""
    point = _RESUME_POINTS.get(key)
    if point is None or since <= 0 or point[0] != since:
        return 0
    try:
        st = os.stat(source_path)
        if st.st_ino != point[2] or st.st_size < point[1]:
            return 0
        with open(source_path, "rb") as f:
            f.seek(point[1] - 1)
            return point[1] if f.read(1) == b"\n" else 0
    except OSError:
        return 0


def _path_mtime(path: Path) -> datetime | None:
    """Sync helper, same blocking-call-lint reasoning as `_path_is_file`. None when the
    path doesn't exist (nothing to compare against, never an error)."""
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
    except OSError:
        return None


def _write_dest(path: Path, content: bytes) -> None:
    """Sync helper, same blocking-call-lint reasoning as `_path_is_file`. Raw bytes
    (0052): the write side of the same byte-exact promise `_path_is_file` makes. An
    existing file at `path` is parked, never overwritten (`_park_superseded`)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _park_superseded(path)
    path.write_bytes(content)


_REMATERIALIZE_PAGE_LINES = 2000  # rows fetched per soul_lines page during a streamed write
_REWRAP_BROKEN_SAMPLE_CAP = 100  # rewrap_soul_lines_key's own bound on per-row broken
                                 # samples -- see that function's own docstring


def _open_tmp_writer(target: Path) -> tuple[Any, Path]:
    """A sibling temp file, same directory as `target` (so the final rename is same-
    filesystem and atomic): the streaming half of `rematerialize_to_disk`'s own
    promise that a broken chain writes NOTHING at `target`. Every line lands in the temp
    file first, verified as it's written, and only a fully clean pass ever gets renamed
    onto the real destination. Sync helper, same blocking-call-lint reasoning as
    `_path_is_file`/`_write_dest`."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f"{target.name}.osiris-tmp-{uuid.uuid4().hex}")
    return open(tmp, "wb"), tmp  # noqa: SIM115 (lifetime spans a whole async streaming loop)


def _discard_tmp(f: Any, tmp: Path) -> None:
    """Close and delete the temp writer. A broken chain or a raised exception mid-
    stream must leave no half-written file anywhere a caller could mistake for the real
    thing, temp name included."""
    f.close()
    tmp.unlink(missing_ok=True)


def _park_superseded(target: Path) -> Path | None:
    """Move whatever already sits at `target` into a sibling `.superseded-stubs/` directory
    (a timestamped, id-preserving name) instead of overwriting it. Constitution 3 applied
    to disk: the store is canon and a slug's file is a CACHE of it, but a cache the store
    never ingested (a divergent fork, a truncated stub, a copy from a cwd the seat has since
    left) is still evidence, never deleted. Two levels below `~/.claude/projects/<slug>/`,
    so neither the harness's own session listing nor `locate_current_transcript`'s
    one-level `*/*.jsonl` glob can ever pick the parked copy back up as the freshest.
    This follows an earlier precedent for a similarly shadowing stub, made the
    materializer's standing rule rather than a one-off hand move. Returns where it went,
    None when nothing was there. Sync helper, same blocking-call-lint reasoning as
    `_write_dest`."""
    if not target.exists():
        return None
    park_dir = target.parent / ".superseded-stubs"
    park_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    parked = park_dir / f"{target.stem}-superseded-{stamp}{target.suffix}"
    target.replace(parked)
    return parked


def _finalize_tmp(f: Any, tmp: Path, target: Path) -> None:
    """Close the temp writer and atomically rename it onto `target`: the moment a
    streamed rematerialize actually becomes visible at its destination, all at once,
    never as a partially-written file a concurrent reader could observe mid-stream.
    An existing file at `target` is PARKED first (`_park_superseded`), never overwritten."""
    f.close()
    _park_superseded(target)
    tmp.replace(target)


def _chain_hash(prev_hash: str | None, raw_line: bytes) -> str:
    """sha256(prev_hash_bytes + raw_line_bytes): a gap or a tampered line breaks the
    chain from that point on, detectable by re-walking and recomputing, never by trusting
    a stored hash in isolation. Hashes the RAW BYTES directly (0052), no
    `str.encode("utf-8")` re-derivation step to silently diverge from what was actually
    stored."""
    h = hashlib.sha256()
    if prev_hash is not None:
        h.update(prev_hash.encode("utf-8"))
    h.update(raw_line)
    return h.hexdigest()


def _crush_row_dict(row: tuple[Any, ...]) -> dict[str, Any]:
    """One `messages` SQL row (fetched in `_CRUSH_ROW_COLUMNS` order) as a dict: the
    shape `_crush_line_bytes` canonicalizes."""
    return dict(zip(_CRUSH_ROW_COLUMNS, row, strict=True))


def _crush_line_bytes(row: dict[str, Any]) -> bytes:
    """The verbatim unit for a SQLite-backed harness, closing the gap soul store piece
    1 named: "Crush is SQLite-backed... out of scope here on purpose". The equivalent
    of one JSONL line for claude-code, where crush has no line-oriented file at all,
    only `messages` rows in a shared crush.db.

    A CANONICAL, DETERMINISTIC ENCODING, not a copy of any file's bytes (there is no
    file to be byte-exact to here): `json.dumps(row, sort_keys=True)` so re-reading
    the SAME row always re-encodes to the IDENTICAL bytes, which the hash chain's own
    idempotent-resume law depends on (ingest_crush_session must never re-chain a
    session differently on a second pass over unchanged rows).

    `parts` (crush's own JSON-in-a-TEXT-column message body) rides as its RAW STORED
    STRING VALUE, never re-parsed: a malformed `parts` value must never break ingest,
    and re-parsing valid JSON and re-serializing it is an unnecessary second place this
    byte shape could silently drift from what the row actually held."""
    return json.dumps(row, sort_keys=True, ensure_ascii=False).encode("utf-8")


def _hash_rows(
    harness: str, anchor_sid: str, lines: list[bytes], start_idx: int,
    prev_hash: str | None,
) -> tuple[list[tuple[str, str, int, bytes, str, str | None]], int, str | None]:
    """Build `soul_lines` rows for `lines`, continuing the hash chain from `(start_idx,
    prev_hash)`: the one row-construction shape `ingest_path` and `splice_sources` both
    need, extracted so a caller ingesting several sources in sequence for one anchor_sid
    (splice_sources) chains them exactly the way a single growing file chains its own
    lines, rather than a second, drifting copy of this loop."""
    rows: list[tuple[str, str, int, bytes, str, str | None]] = []
    idx = start_idx
    for raw_line in lines:
        line_hash = _chain_hash(prev_hash, raw_line)
        rows.append((harness, anchor_sid, idx, raw_line, line_hash, prev_hash))
        prev_hash = line_hash
        idx += 1
    return rows, idx, prev_hash


def _encrypt_rows(
    rows: list[tuple[str, str, int, bytes, str, str | None]],
) -> list[tuple[str, str, int, bytes, str, str | None, int]]:
    """ENCRYPTION AT REST: applied to `_hash_rows`'s own OUTPUT, never inside it.
    `_hash_rows` is dual-purpose (row construction for a write, AND
    `_iter_verified_lines`'s cold-tier re-verification, which recomputes the chain over
    ALREADY-DECRYPTED plaintext and must never see ciphertext), so `line_hash` (index 4)
    stays computed over PLAINTEXT `raw_line` (index 3) by `_hash_rows` itself, unchanged,
    and THIS function only re-wraps the already-hashed tuple's `raw_line` field in
    Fernet ciphertext right before it reaches an INSERT. A key rotation therefore never
    needs to re-derive any hash, only re-encrypt the stored ciphertext column, in place,
    with the chain untouched.

    DEGRADES TO LEGACY PLAINTEXT WHEN NO KEY EXISTS (THE FIRST KEY MUST COME FROM
    THE NORMAL CLI): `get_soul_fernet()`'s own `SoulKeyMissing` used to propagate
    straight out of here, crashing whatever ingest call reached it first; now caught,
    warned ONCE per process (`_warn_soul_key_missing_once`, never once per row/call,
    since an ingest loop can hit this thousands of times a minute on a busy box), and
    every row in THIS batch writes as plain `raw_line` (`is_encrypted()`'s own prefix
    check already tells every reader apart from real ciphertext, the same fallback
    legacy pre-encryption rows have always used).

    COMPRESS BEFORE ENCRYPT (storage redesign): each line is compressed, then sealed, and
    the row carries a seventh field, the codec, which the INSERT stores in `soul_lines.codec`
    (0 = no key, so plain; the background re-encode treats that as work to do once a key
    exists). `line_hash` is untouched: it stays over the plaintext line."""
    try:
        fernet = get_soul_fernet()
    except SoulKeyMissing as exc:
        _warn_soul_key_missing_once(exc)
        return [(*row, 0) for row in rows]
    sealed: list[tuple[str, str, int, bytes, str, str | None, int]] = []
    for harness, anchor_sid, idx, raw_line, line_hash, prev_hash in rows:
        token, codec = seal_line(fernet, raw_line)
        sealed.append((harness, anchor_sid, idx, token, line_hash, prev_hash, codec))
    return sealed


def _cold_lines(plain: bytes) -> list[bytes]:
    """The lines of an opened cold blob, unpacked in pieces: every line was stored with a line end
    after it, so what stands before each of these is the raw line as it was, nothing cut off."""
    out: list[bytes] = []
    carry = b""
    with gzip.GzipFile(fileobj=io.BytesIO(plain)) as f:
        while piece := f.read(pieces.PIECE):
            *whole, carry = (carry + piece).split(b"\n")
            out.extend(whole)
    return [*out, carry] if carry else out


def _open_cold(fernet: Any, blob: bytes) -> list[bytes]:
    """The lines of a stored cold blob, sealed or from before the sealing. Seconds for a large
    session: call it from a side thread."""
    return _cold_lines(fernet.decrypt(blob) if is_encrypted(blob) else blob)


def _open_rows(fernet: Any, rows: list[asyncpg.Record]) -> list[bytes]:
    """The plain lines of one page of stored rows. Long lines take a while: from a side thread."""
    return [(open_line(fernet, rl) if is_encrypted(rl) else rl)
            for rl in (bytes(r["raw_line"]) for r in rows)]


def _accumulate_resume_diagnostics(
    lines: list[bytes], total: int, count: int, lines_total: int,
    last_boundary_bytes: int | None, last_boundary_lines: int | None,
) -> tuple[int, int, int, int | None, int | None]:
    """The core of `resume_diagnostics`'s own per-page loop, extracted so a cold read (one
    page, every line at once) and a hot read (many pages, one DB fetch each) share the
    identical accounting instead of two copies of the same boundary-counting logic
    drifting apart."""
    for raw in lines:
        if all(marker in raw for marker in _COMPACT_BOUNDARY_MARKERS):
            count += 1
            last_boundary_bytes = total
            last_boundary_lines = lines_total
        total += len(raw) + 1  # +1: the newline `soul_lines` doesn't store itself
        lines_total += 1
    return total, count, lines_total, last_boundary_bytes, last_boundary_lines


def _addressable_entries(lines: list[bytes]) -> list[tuple[int, str, str | None]]:
    """`(line_idx, uuid, parentUuid)` for every `user`/`assistant` line: the entry types
    a human or an agent can meaningfully ask to SEEK to (`rematerialize_to_disk(upto=...)`).
    `queue-operation`/`mode`/`last-prompt`/`custom-title`/`agent-name` lines carry no
    `uuid` at all and are naturally excluded; `attachment` lines DO carry a real `uuid`/
    `parentUuid` and a genuine link in the harness's own chain (found live, in a
    real splice between two session files, whose false-positive orphan was traced to
    this exact gap) but are never a valid seek target: a caller must never land a
    resume on a hook-injected attachment. Chain-CONTINUITY verification must NOT use
    this function; see `_chain_linked_entries` below, the ONLY correct input to that
    check. Two named functions, not one with a flag: a flag invites exactly the
    conflation that produced the false positive."""
    out: list[tuple[int, str, str | None]] = []
    for idx, raw in enumerate(lines):
        try:
            d = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(d, dict) or d.get("type") not in ("user", "assistant"):
            continue
        u = d.get("uuid")
        if isinstance(u, str) and u:
            out.append((idx, u, d.get("parentUuid")))
    return out


def _chain_linked_entries(lines: list[bytes]) -> list[tuple[int, str, str | None]]:
    """`(line_idx, uuid, parentUuid)` for EVERY line that carries a `uuid`, regardless of
    `type`: the correct, and ONLY correct, input to a chain-continuity walk. Found live:
    `verify_jsonl_chain_boundary`'s first draft used `_addressable_entries` (user/
    assistant only) and reported a false "orphan" on both halves of a real cwd-move
    splice, at the identical relative position (the second real entry after each
    session's own cwd-move cut), traced to `type:"attachment"` lines, which genuinely
    chain (`uuid`/`parentUuid` both real, verified by direct inspection of the raw file)
    but were invisible to that walk. The earlier by-hand proof that first verified this
    splice got the right answer by luck: it checked only the JOIN (B's first entry's
    parentUuid against A's last), never B's own full internal continuity; this function
    is what that protocol should have used throughout. Never use this for a SEEK target
    (`rematerialize_to_disk`'s own `upto`): an attachment is a real chain link but never
    a place a caller should land a resume; `_addressable_entries` stays the only
    accepted seek-target function, unchanged."""
    out: list[tuple[int, str, str | None]] = []
    for idx, raw in enumerate(lines):
        try:
            d = json.loads(raw)
        except (json.JSONDecodeError, UnicodeDecodeError):
            continue
        if not isinstance(d, dict):
            continue
        u = d.get("uuid")
        if isinstance(u, str) and u:
            out.append((idx, u, d.get("parentUuid")))
    return out


def _confession_line(seek_entry: dict[str, Any], withheld: int) -> bytes:
    """The withheld-entries notice, ratified as a standing rule: a guard that states its
    own condition is worth having even on the day it never fires. A synthetic `user`-
    typed entry, `isMeta: true` matching the marker real hook-injected content already
    carries (so osiris's own mining/rendering skips it the same way it already skips
    other isMeta lines), chained onto the seek point as its `parentUuid` so it reads as
    the NEXT thing that happened, not a foreign insert. Never a fabricated compaction:
    this states a fact about what was withheld, never invents what the model itself
    would have summarized.

    UNVERIFIED against a live Claude Code resume as of this build; see
    `rematerialize_to_disk`'s own docstring."""
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    text = (f"[osiris] this session was resumed as of an earlier point in its own "
            f"history: {withheld} later entr{'y' if withheld == 1 else 'ies'} exist in "
            f"the stored record but were withheld from this transcript. Ask osiris to "
            f"rematerialize the full session if you need them.")
    entry = {
        "parentUuid": seek_entry.get("uuid"),
        "isSidechain": False,
        "isMeta": True,
        "type": "user",
        "message": {"role": "user", "content": text},
        "uuid": str(uuid.uuid4()),
        "timestamp": now,
        "sessionId": seek_entry.get("sessionId"),
        "cwd": seek_entry.get("cwd"),
    }
    return json.dumps(entry).encode("utf-8")


def verify_jsonl_chain_boundary(file_a: str, file_b: str) -> str | None:
    """Is `file_b` genuinely the CONTINUATION of `file_a`, one gapless conversation cut
    by a mid-session cwd move (generalized from an earlier by-hand proof on a real
    split pair, so a future pair is never spliced on the strength of a same-session-id
    coincidence alone), or two things that merely share a session id?
    None means clean; otherwise the reason, matching `resume_verdict`'s own shape.

    THREE CHECKS, the same ones that earlier by-hand proof ran, and no more: (1) `file_b`'s
    FIRST chain-linked entry's `parentUuid` must equal `file_a`'s LAST chain-linked
    entry's `uuid`, the literal join point; (2) zero `uuid` overlap between the two
    files, i.e. two genuinely different halves, never the same content ingested twice
    under different names; (3) every entry in `file_b` (after its first, already checked
    by (1)) must have a `parentUuid` resolving to a `uuid` seen earlier in `file_a` or
    `file_b`: "B entries whose parent is in neither file: ZERO". `file_a`'s OWN internal
    structure is trusted, not re-audited: it is a real, harness-written prefix already
    ingested as itself; this function's job is the JOIN, not a second from-scratch chain
    audit of content nobody is disputing.

    WALKS `_chain_linked_entries` (every uuid-bearing line), NEVER `_addressable_entries`
    (user/assistant only, the seek-only function): found live, the first draft used the
    addressable-only walk and reported a false orphan on both halves of a real split pair
    at the identical relative position (the second real entry after each session's own
    cwd-move cut), because `type:"attachment"` lines carry real chain links this walk
    must see. That earlier by-hand protocol got the right answer by luck: it checked
    only the join, never file_b's full internal continuity, so it never hit this gap.

    A file with NO chain-linked entries at all can never be verified as either half of a
    chain: refused, not silently treated as trivially clean."""
    a, b = (_chain_linked_entries([ln for part in _iter_complete_line_batches(f) for ln in part])
            for f in (file_a, file_b))
    if not a:
        return f"{file_a} has no uuid-bearing entries: nothing to verify"
    if not b:
        return f"{file_b} has no uuid-bearing entries: nothing to verify"
    uuids_a = {u for _, u, _ in a}
    uuids_b = {u for _, u, _ in b}
    overlap = uuids_a & uuids_b
    if overlap:
        return (f"uuid overlap between {file_a} and {file_b}: {sorted(overlap)[:5]!r}, "
                f"not two distinct halves of one conversation")
    last_a_uuid = a[-1][1]
    first_b_uuid, first_b_parent = b[0][1], b[0][2]
    if first_b_parent != last_a_uuid:
        return (f"chain broken at the join: {file_b}'s first entry ({first_b_uuid}) has "
                f"parentUuid={first_b_parent!r}, expected {file_a}'s last entry "
                f"({last_a_uuid!r})")
    seen: set[str] = set(uuids_a)
    for i, (_, u, parent) in enumerate(b):
        if i > 0 and parent is not None and parent not in seen:
            return (f"orphan entry {u} in {file_b}: its parentUuid {parent!r} matches "
                    f"nothing in {file_a} or earlier in {file_b}")
        seen.add(u)
    return None


class _ChainBroken(Exception):
    """Raised by `SoulStore._iter_verified_lines` on the FIRST gap/mismatch/corrupt-cold
    blob it finds. This class exists to consolidate verification into one verified
    reader before encryption, not three copies of the same verify loop. `receipt`
    carries the EXACT `{"error", "verified_through"}` shape every caller already
    returned before this consolidation: each caller catches this and maps it onto its
    own pre-existing contract, so nothing downstream needs to learn a new error shape."""

    def __init__(self, receipt: dict[str, Any]) -> None:
        super().__init__(receipt.get("error", "chain broken"))
        self.receipt = receipt


@dataclass(frozen=True)
class RoundTripReport:
    """verify_round_trip_sample's own receipt, ratified after a full sweep: `failures`
    is the same shape as before (a list of {"anchor_sid", "error"} dicts); [] still
    means every COMPARED session verified byte-identical. `skipped_live` is a SEPARATE,
    named count of sessions still being actively appended to at sweep time (never
    silently folded into "clean"): a caller must report both, e.g. "0 failures, skipped
    live: 2", not just the failure count. `cwd_rewrites` is a THIRD, separate count: a
    session `heal_slug_transcripts`' own sanctioned re-addressing (mounts.py,
    `_rewrite_transcript_cwd`) touched since it was soul-stored. That tool changes only
    each line's own `cwd` field, deliberately preserving mtime (so `skipped_live`'s own
    guard never catches it); a byte mismatch that STILL matches once every `cwd` field
    is normalized out is this named, benign class, never folded into `failures` (a real
    corruption/tamper alarm) or silently into a clean pass either.

    `legacy_count`: how many of THIS sample's sessions were still legacy plaintext. The
    round-trip check itself is fallback-tolerant, so a legacy row verifies clean same as
    an encrypted one; this count is the ONLY signal in this receipt that the migration
    (`encrypt_existing_soul_lines`) still has work left, so a caller never reads a clean
    pass as "fully encrypted" when it isn't yet."""

    failures: list[dict[str, str]] = field(default_factory=list)
    skipped_live: int = 0
    cwd_rewrites: int = 0
    legacy_count: int = 0

    def __bool__(self) -> bool:
        """Truthy iff there are real failures: lets a caller write `if report:` for
        the alarm-worthy case without spelling out `.failures`, matching how the old
        bare-list return read at call sites before this became a dataclass."""
        return bool(self.failures)


class SoulStore:
    """The append-only, content-bearing transcript store.

    Harness-agnostic: accepts a list of HarnessAdapters to discover session files.
    Defaults to Claude JSONL, DSH zstd, and Crush SQLite in order.
    """

    def __init__(
        self, pool: asyncpg.Pool, adapters: list[HarnessAdapter] | None = None,
    ) -> None:
        self.pool = pool
        self._adapters = adapters or _default_adapters()

    def _detect_harness(self, source_path: str) -> str:
        """Auto-detect harness from a source path by trying each adapter's discover_at.
        Defaults to 'claude-code' for backward compatibility."""
        from pathlib import Path
        p = Path(source_path)
        for adapter in self._adapters:
            discover_at = getattr(adapter, "discover_at", None)
            if discover_at is not None:
                try:
                    locator = discover_at(p)
                    if locator is not None:
                        return str(locator.harness)
                except Exception:  # noqa: BLE001
                    continue
        return "claude-code"

    def _claude_code_adapters(self) -> list[HarnessAdapter]:
        """`backfill()`'s own default: piece 1's claude-code-only scope, filtered out of
        `self._adapters`' full set by class name rather than a second adapter list, so a
        future adapter this instance was constructed with (a custom claude-code variant,
        say) still participates without a maintained duplicate registry."""
        return [a for a in self._adapters if type(a).__name__ == "ClaudeJsonlAdapter"]

    async def _progress(
        self, anchor_sid: str, harness: str = "claude-code",
    ) -> tuple[int, str | None]:
        """(last_line_idx, last_hash) already ingested for this session, or (0, None).
        `harness` defaults to 'claude-code' for backward compatibility with existing rows."""
        row = await self.pool.fetchrow(
            "SELECT last_line_idx, last_hash FROM soul_sessions "
            "WHERE harness=$1 AND anchor_sid=$2", harness, anchor_sid)
        if row is None:
            return 0, None
        return int(row["last_line_idx"]), row["last_hash"]

    async def _checkpoint(
        self, harness: str, anchor_sid: str, source_path: str, idx: int,
        prev_hash: str | None, *, conn: Any = None,
    ) -> None:
        """One batch's worth of progress, committed: the same upsert `ingest_path`
        always ran once at the end, now run once per batch so an interrupted 300MB+
        ingest (the first backfill run covers roughly 2,070 files and is expected to be
        interrupted) resumes from its last committed BATCH, not from scratch.

        `conn` (the checkpoint race): pass the SAME connection `ingest_path` just
        inserted this batch's soul_lines rows on, still inside its own open transaction;
        this upsert then commits ATOMICALLY with those rows, never as a second, separate
        write a process death between the two could split. Defaults to `self.pool` (a
        fresh connection, its own implicit transaction) for every other caller that
        doesn't need that guarantee (there is currently only one: none, since
        `splice_sources` already does both writes in one transaction of its own,
        unrelated to this method)."""
        executor = conn if conn is not None else self.pool
        await executor.execute(
            "INSERT INTO soul_sessions "
            "   (harness, anchor_sid, source_path, last_line_idx, last_hash) "
            "VALUES ($1, $2, $3, $4, $5) "
            "ON CONFLICT (harness, anchor_sid) DO UPDATE "
            "   SET last_ingested_at = now(), "
            "       last_line_idx = EXCLUDED.last_line_idx, "
            "       last_hash = EXCLUDED.last_hash, "
            "       source_path = EXCLUDED.source_path",
            harness, anchor_sid, source_path, idx, prev_hash,
        )

    @one_key
    async def ingest_path(
        self, source_path: str, anchor_sid: str, harness: str | None = None,
    ) -> int:
        """Eat every line of `source_path` not yet ingested for `anchor_sid`. Idempotent:
        re-running over an unchanged file appends nothing (progress already covers every
        line). Returns the count of NEW lines ingested. Never re-reads or re-hashes lines
        already stored: the chain resumes from last_hash, exactly where it left off.

        STREAMS THE SOURCE IN BOUNDED BATCHES: measured ~881MB peak RSS ingesting a real
        307MB session the old whole-file way (read the entire file, split every line,
        build one giant rows list, one executemany), not viable in a long-lived shared
        process (osiris-worker, or an on-demand ingest called from inside a resume
        request) serving other work at the same time. This version reads via
        `_iter_complete_line_batches` (bounded chunks, never the whole file in memory)
        and INSERTs + checkpoints progress once per batch of `_INGEST_BATCH_LINES`
        lines, so peak memory is O(batch size) regardless of file size, and an
        interruption mid-file resumes from the last committed batch rather than redoing
        the whole ingest. SAME CONTRACT as before: same return value (count of new
        lines), same idempotence, same signature; every existing resume-path caller
        needs no changes.

        `harness` names the harness that owns this transcript (e.g. 'claude-code', 'dsh',
        'crush'). When None, it's auto-detected from `self._adapters` by matching
        `source_path` to an adapter's discovery."""
        await ensure_dictionaries(self.pool)
        harness = harness or self._detect_harness(source_path)
        since, prev_hash = await self._progress(anchor_sid, harness=harness)
        resume_key = (harness, anchor_sid, source_path)
        start_offset = _resume_offset(resume_key, since, source_path)
        seen = since if start_offset else 0  # the lines before the offset are already counted
        idx = since
        total_new = 0
        progress = [start_offset]
        try:
            inode: int | None = os.stat(source_path).st_ino  # before the read: see _RESUME_POINTS
        except OSError:
            inode = None
        batches = _iter_complete_line_batches(
            source_path, start_offset=start_offset, progress=progress)
        # read in a side thread: a file of hundreds of megabytes is skipped line by line first
        while (batch := await asyncio.to_thread(next, batches, None)) is not None:
            # skip lines already ingested: counted, never hashed or held past this loop
            skip = max(0, since - seen)
            seen += len(batch)
            new_lines = batch[skip:]
            if not new_lines:
                continue
            rows = []
            for raw_line in new_lines:
                line_hash = _chain_hash(prev_hash, raw_line)
                rows.append((harness, anchor_sid, idx, raw_line, line_hash, prev_hash))
                prev_hash = line_hash
                idx += 1
            sealed = await asyncio.to_thread(_encrypt_rows, rows)
            async with self.pool.acquire() as conn:
                async with conn.transaction():
                    await conn.executemany(
                        "INSERT INTO soul_lines "
                        "   (harness, anchor_sid, line_idx, raw_line, line_hash, "
                        "    prev_hash, codec) "
                        "VALUES ($1, $2, $3, $4, $5, $6, $7) "
                        "ON CONFLICT (harness, anchor_sid, line_idx) DO NOTHING",
                        sealed,
                    )
                    # THE CHECKPOINT RACE: same connection, still inside the SAME
                    # transaction as the soul_lines insert above. A process death
                    # between the two used to leave soul_lines rows committed with no
                    # soul_sessions row at all, so _progress/_last_ingested_at both read
                    # the session as never-ingested (confirmed live: 89 orphaned
                    # soul_lines rows, zero soul_sessions rows, for hours). Now both
                    # commit together or neither does.
                    await self._checkpoint(
                        harness, anchor_sid, source_path, idx, prev_hash, conn=conn)
            total_new += len(rows)
        if inode is not None and idx > 0 and seen == idx:
            if len(_RESUME_POINTS) >= _RESUME_POINTS_MAX:
                _RESUME_POINTS.clear()
            _RESUME_POINTS[resume_key] = (idx, progress[0], inode)
        else:
            _RESUME_POINTS.pop(resume_key, None)
        if total_new == 0 and since > 0 and seen == since:
            # THE STORE'S CLOCK IS "LAST SYNCED", NOT "LAST GREW": a full scan that
            # finds the file holds EXACTLY the lines the store already has is a
            # verified sync, and `last_ingested_at` must say so. Before this, a scan
            # with nothing new never touched the row, so a file whose mtime had moved
            # for any reason other than growth (a byte-identical re-materialize, a
            # copy, a `touch`) read as "LIVE, modified more recently than the store's
            # last ingest" forever, and every resume refused to serve the stored
            # record and fell back to a stale copy. Only an EXACT match earns the
            # touch: a shorter file (a stale partial) is never mistaken for the
            # canonical copy, and a longer one already took the checkpoint above.
            await self._touch(harness, anchor_sid, source_path)
        return total_new

    async def _touch(self, harness: str, anchor_sid: str, source_path: str) -> None:
        """Stamp `last_ingested_at = now()` (and the path just verified as complete) on a
        session the store re-scanned and found fully ingested; see `ingest_path`."""
        await self.pool.execute(
            "UPDATE soul_sessions SET last_ingested_at = now(), source_path = $3 "
            "WHERE harness = $1 AND anchor_sid = $2",
            harness, anchor_sid, source_path,
        )

    async def forget_and_reingest(
        self, source_path: str, anchor_sid: str, harness: str | None = None,
    ) -> dict[str, Any]:
        """THE SANCTIONED EXCEPTION TO APPEND-ONLY: `heal_slug_transcripts`' own
        re-addressing (mounts.py, `_rewrite_transcript_cwd`) rewrites the `cwd` field on
        every cwd-carrying line of an already-soul-stored transcript, a real, in-place
        edit to lines `ingest_path` has already chained. `ingest_path` can never repair
        this itself: it only ever appends past its own checkpoint
        (`soul_sessions.last_line_idx`), blind to a content change at an EARLIER
        `line_idx`. Pointed at the rewritten file, it would find every touched line
        already "ingested" by index and append nothing, leaving the store's copy
        silently stale forever (the exact divergence `verify_round_trip_sample`'s own
        `cwd_rewrites` class now names but never fixes on its own).

        NOT A BESPOKE PARTIAL RESPLICE: `_rewrite_transcript_cwd` touches every cwd-
        carrying line, which in practice is most or all of a real transcript; a full
        re-chain is both simpler AND more correct than trying to patch just the touched
        lines and recompute every downstream hash by hand. Deletes this anchor_sid's
        existing `soul_lines`/`soul_lines_cold`/`soul_sessions` rows (one transaction,
        so a crash mid-delete never leaves a half-forgotten session; `ingest_path`
        would otherwise resume from a checkpoint that no longer has the rows it thinks
        it does) then calls `ingest_path` UNCHANGED, which reads `_progress` as (0, None)
        for a session it now finds no record of and re-chains the WHOLE current file
        fresh: the same proven, tested, batched/streaming machinery every real ingest
        already uses, never a second hash-chain implementation.

        NEVER SILENT: returns `{"reingested": True, "lines": N}`, or `{"reingested":
        False, "reason": "never soul-stored: nothing to reconcile"}` when this
        anchor_sid was never ingested in the first place (a cwd heal on a session this
        store has no opinion about is not this function's concern)."""
        harness = harness or self._detect_harness(source_path)
        existing = await self.pool.fetchval(
            "SELECT 1 FROM soul_sessions WHERE harness=$1 AND anchor_sid=$2",
            harness, anchor_sid)
        if not existing:
            return {"reingested": False,
                    "reason": "never soul-stored: nothing to reconcile"}
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "DELETE FROM soul_lines WHERE harness=$1 AND anchor_sid=$2",
                    harness, anchor_sid)
                await conn.execute(
                    "DELETE FROM soul_lines_cold WHERE harness=$1 AND anchor_sid=$2",
                    harness, anchor_sid)
                await conn.execute(
                    "DELETE FROM soul_sessions WHERE harness=$1 AND anchor_sid=$2",
                    harness, anchor_sid)
        n = await self.ingest_path(source_path, anchor_sid, harness=harness)
        return {"reingested": True, "lines": n}

    async def ingest_crush_session(
        self, db_path: str, session_id: str, anchor_sid: str,
    ) -> int:
        """VERBATIM INGEST FOR CRUSH: closes the gap soul store piece 1 named on day
        one ("Crush is SQLite-backed... needs its own verbatim strategy, out of scope
        here on purpose"), this IS that strategy. One `messages` row is the verbatim
        unit (`_crush_line_bytes`), hash-chained through the SAME `soul_lines` schema
        and `_hash_rows` every other harness already uses; `harness='crush'` is the
        only thing that differs from `ingest_path`.

        RESUMABLE THE SAME WAY `ingest_path` IS: `soul_sessions.last_line_idx` tracks
        how many messages (by `rowid` order, matching `read_turns`'s own ordering) are
        already ingested for `(harness='crush', anchor_sid)`; only new rows are
        hashed and inserted, never a full re-chain. `db_path` (crush.db's own path) is
        recorded as `source_path`; ONE crush.db holds MANY sessions, so it is never
        sufficient alone to scope a read: `(harness, anchor_sid)` is what actually
        does that, same as it already must for a spliced multi-file claude-code chain.

        Read via `asyncio.to_thread` (sqlite3 is a blocking C extension; this module
        already keeps every DB call off the event loop the same way `verify_round_
        trip_sample`'s own `_hash_file_streamed` call does). Returns the count of NEW
        messages ingested: 0 both when the session has no new messages and when
        `db_path`/`session_id` resolve to nothing (a vanished or malformed db is a
        skip, never a raised exception, matching `backfill`'s own per-session
        tolerance)."""
        await ensure_dictionaries(self.pool)
        import sqlite3

        def _read_rows() -> list[tuple[Any, ...]]:
            try:
                conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
            except sqlite3.Error:
                return []
            try:
                cols = ", ".join(_CRUSH_ROW_COLUMNS)
                return conn.execute(
                    f"SELECT {cols} FROM messages WHERE session_id = ? "
                    "ORDER BY rowid ASC", (session_id,),
                ).fetchall()
            except sqlite3.Error:
                return []
            finally:
                conn.close()

        rows = await asyncio.to_thread(_read_rows)
        if not rows:
            return 0
        idx, prev_hash = await self._progress(anchor_sid, harness=_CRUSH_HARNESS)
        new_rows = rows[idx:]
        if not new_rows:
            return 0
        lines = [_crush_line_bytes(_crush_row_dict(r)) for r in new_rows]
        hashed, next_idx, next_prev = _hash_rows(
            _CRUSH_HARNESS, anchor_sid, lines, idx, prev_hash)
        sealed_hashed = await asyncio.to_thread(_encrypt_rows, hashed)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.executemany(
                    "INSERT INTO soul_lines "
                    "   (harness, anchor_sid, line_idx, raw_line, line_hash, "
                    "    prev_hash, codec) "
                    "VALUES ($1, $2, $3, $4, $5, $6, $7) "
                    "ON CONFLICT (harness, anchor_sid, line_idx) DO NOTHING",
                    sealed_hashed,
                )
                await self._checkpoint(
                    _CRUSH_HARNESS, anchor_sid, db_path, next_idx, next_prev, conn=conn)
        return len(new_rows)

    async def backfill_crush(self, *, limit_per_db: int = 0) -> dict[str, int]:
        """The periodic sweep for crush, mirroring `backfill`'s own claude-code sweep
        but over `CrushSqliteAdapter.enumerate()`'s session locators instead of files:
        every crush session this box can discover gets `ingest_crush_session`'d.
        INCREMENTAL BY CONSTRUCTION (not a stat-gate like `backfill`'s own file-mtime
        check, since one crush.db holds many sessions, so the FILE'S mtime moving says
        nothing about which session changed): `ingest_crush_session` already resumes
        from `last_line_idx` and returns 0 new rows on an unchanged session, so a
        steady-state sweep costs one SQLite query per session, never a full re-chain.

        One bad session must not abort the sweep (`backfill`'s own per-session
        try/except law). Returns `{db_path: sessions_touched}`: sessions with at
        least one new message ingested, mirroring `backfill`'s own per-adapter count
        shape closely enough for a caller summing totals to stay simple."""
        from src.ingest.harness.crush_sqlite import CrushSqliteAdapter

        counts: dict[str, int] = {}
        per_db: dict[str, int] = {}
        for locator in CrushSqliteAdapter().enumerate():
            db_path = locator.source_path
            if limit_per_db and per_db.get(db_path, 0) >= limit_per_db:
                continue
            try:
                new = await self.ingest_crush_session(
                    db_path, locator.session_id, locator.anchor_sid)
            except Exception:  # noqa: BLE001 (one bad session must not abort the sweep)
                continue
            if new:
                counts[db_path] = counts.get(db_path, 0) + 1
                per_db[db_path] = per_db.get(db_path, 0) + 1
        return counts

    async def ingest_dsh_session(
        self, source_path: str, anchor_sid: str,
    ) -> int:
        """VERBATIM INGEST FOR DSH: closes the soul_sessions gap `backfill()`
        deliberately left open. `DshSessionAdapter` is registered in
        `_default_adapters()` for DISCOVERY (transcript_store.py's own harness_turns
        sweep already ingests every DSH session cleanly through it), but `backfill()`
        filters down to `_claude_code_adapters()` only, for the exact reason
        `ingest_crush_session`'s own docstring already names for Crush: `ingest_path`
        raw-byte-splits its SOURCE FILE on `\\n`, which would silently mangle a DSH
        session's zstd-COMPRESSED bytes into garbage "lines" rather than erroring.
        Confirmed live: harness_turns held all six DSH sessions on this box;
        soul_sessions held zero.

        UNLIKE CRUSH, a DSH session's own content IS a real byte-exact JSONL once
        decompressed: there is no synthetic row to canonicalize, the SAME verbatim-
        line law `ingest_path` already holds for claude-code, just sourced from `zstd
        -dc`'s own stdout bytes (`_decompress_bytes`, never `_decompress`'s lossy
        `str` + `.splitlines()`, which silently mangles a literal NUL byte and splits
        on far more than `\\n`, exactly the class of bug 0052 named for claude-code's
        own direct file read) rather than a direct `Path.read_bytes()`.

        RESUMABLE THE SAME WAY `ingest_path` IS: `soul_sessions.last_line_idx` tracks
        how many decompressed lines are already ingested for `(harness='dsh',
        anchor_sid)`. The harness rewrites the WHOLE compressed file fresh on every
        save (there is no way to append to a zstd frame in place), but its own
        decompressed content only ever GROWS with new lines appended after the ones
        already chained (confirmed against `read_turns`'s own `since_idx` contract,
        which depends on exactly this), so slicing `all_lines[idx:]` after a full
        re-decompress resumes correctly, the same way a re-read of a growing JSONL
        file does for claude-code; it just always pays the decompress cost, never a
        partial file read.

        Returns the count of NEW lines ingested: 0 both when the file has no new
        lines and when `source_path` resolves to nothing decompressible (missing,
        corrupt, zstd unavailable), a skip, never a raised exception, matching
        `backfill`'s own per-session tolerance."""
        return (await self._ingest_dsh_checked(source_path, anchor_sid))[0]

    async def _ingest_dsh_checked(
        self, source_path: str, anchor_sid: str,
    ) -> tuple[int, bool]:
        """`ingest_dsh_session`'s body, also saying whether the session was READ: (new lines,
        readable). Unreadable (missing, corrupt, no zstd, a timeout, empty) is False, so the
        sweep never treats a failed read as "nothing new"."""
        from src.ingest.harness.dsh import _decompress_bytes

        content = await asyncio.to_thread(_decompress_bytes, Path(source_path))
        if content is None:
            return 0, False
        all_lines = await asyncio.to_thread(_split_lines, content)
        if not all_lines:
            return 0, False
        idx, prev_hash = await self._progress(anchor_sid, harness=_DSH_HARNESS)
        new_lines = all_lines[idx:]
        if not new_lines:
            return 0, True
        hashed, next_idx, next_prev = _hash_rows(
            _DSH_HARNESS, anchor_sid, new_lines, idx, prev_hash)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.executemany(
                    "INSERT INTO soul_lines "
                    "   (harness, anchor_sid, line_idx, raw_line, line_hash, "
                    "    prev_hash) "
                    "VALUES ($1, $2, $3, $4, $5, $6) "
                    "ON CONFLICT (harness, anchor_sid, line_idx) DO NOTHING",
                    hashed,
                )
                await self._checkpoint(
                    _DSH_HARNESS, anchor_sid, source_path, next_idx, next_prev, conn=conn)
        return len(new_lines), True

    async def backfill_dsh(self, *, limit_per_adapter: int = 0) -> dict[str, int]:
        """The periodic sweep for DSH, mirroring `backfill_crush`'s own shape over
        `DshSessionAdapter.enumerate()`'s locators instead of `backfill`'s file-mtime
        stat-gate. A DSH session's SOURCE FILE mtime moving is a real signal (unlike
        crush's shared db), but `ingest_dsh_session` must decompress to know whether
        anything actually grew regardless, so the gate here is the SAME one `ingest_
        dsh_session` itself already pays for: no separate stat-only fast path, just
        `ingest_dsh_session`'s own idempotent-resume (0 new lines on an unchanged
        session) doing the real work.

        One bad session must not abort the sweep (`backfill`'s own per-session
        try/except law). Returns `{source_path: sessions_touched}`: sessions with at
        least one new line ingested, matching `backfill_crush`'s own per-source count
        shape."""
        from src.ingest.harness.dsh import DshSessionAdapter

        counts: dict[str, int] = {}
        per_source: dict[str, int] = {}
        for locator in DshSessionAdapter().enumerate():
            source_path = locator.source_path
            if limit_per_adapter and per_source.get(source_path, 0) >= limit_per_adapter:
                continue
            # A stat gate after all: a session file this process already ingested to its end
            # and that has the same mtime, size and inode has nothing new, and finding that out
            # cost a
            # whole `zstd` decompress per session per tick (~1.5 s a sweep). The stat is taken
            # BEFORE the ingest, so a write during it leaves the file looking changed next time.
            # Process-local: after a restart each file is checked once.
            try:
                st = os.stat(source_path)
                fingerprint: tuple[int, int, int] | None = (
                    st.st_mtime_ns, st.st_size, st.st_ino)
            except OSError:
                fingerprint = None
            if fingerprint is not None and _DSH_INGESTED.get(source_path) == fingerprint:
                continue
            try:
                new, readable = await self._ingest_dsh_checked(source_path, locator.anchor_sid)
            except Exception:  # noqa: BLE001 (one bad session must not abort the sweep)
                continue
            if fingerprint is not None and readable:
                if len(_DSH_INGESTED) >= 4096:
                    _DSH_INGESTED.clear()
                _DSH_INGESTED[source_path] = fingerprint
            if new:
                counts[source_path] = counts.get(source_path, 0) + 1
                per_source[source_path] = per_source.get(source_path, 0) + 1
        return counts

    async def splice_sources(
        self, anchor_sid: str, source_paths: list[str], *, harness: str | None = None,
        verify: bool = True,
    ) -> int:
        """Ingest SEVERAL DIFFERENT source files as one continuous soul_lines chain for
        `anchor_sid`: the operation `ingest_path` cannot do. This was caught before
        shipping the wrong claim: `ingest_path`'s own `since` offset slices INTO the
        given file's own line list, which is correct for re-ingesting the SAME file
        after it has grown, and silently WRONG for a second, different file that
        should continue where the first left off (verified live: a 25-line probe
        transcript split at line 12 and fed through two `ingest_path` calls lost 12 of
        the second half's 13 lines, no error, because `since=12` sliced into a 13-line
        file).

        Reads `_progress` ONCE, then ingests each source's FULL content from ITS OWN line
        0, continuing the running (idx, prev_hash) across every source in a single
        transaction: one soul_lines chain, indistinguishable at read time from a single
        file that never split. `harness` auto-detects off the FIRST source when not
        given. `soul_sessions.source_path` ends up naming the LAST source ingested (same
        "most recent location" convention `ingest_path` already keeps); a caller that
        needs every physical source a chain was spliced from reads soul_lines' own
        distinct raw content, not this one column.

        `verify=True` (default) runs `verify_jsonl_chain_boundary` on every consecutive
        pair before ingesting anything, refusing the WHOLE splice, writing nothing, on the
        first pair that isn't a genuine continuation. An earlier real split pair passed
        this check by hand, but the next pair may not, and a blind append would chain
        them anyway. Pass `verify=False` only for sources already known clean by another
        route (e.g. a caller that ran the check itself moments earlier)."""
        await ensure_dictionaries(self.pool)
        if not source_paths:
            return 0
        if verify:
            for a, b in zip(source_paths, source_paths[1:], strict=False):
                reason = verify_jsonl_chain_boundary(a, b)
                if reason is not None:
                    raise ValueError(f"splice_sources refused: {reason}")
        harness = harness or self._detect_harness(source_paths[0])
        idx, prev_hash = await self._progress(anchor_sid, harness=harness)
        all_rows: list[tuple[str, str, int, bytes, str, str | None]] = []
        for source_path in source_paths:
            lines = [ln for b in _iter_complete_line_batches(source_path) for ln in b]
            rows, idx, prev_hash = _hash_rows(harness, anchor_sid, lines, idx, prev_hash)
            all_rows.extend(rows)
        if not all_rows:
            return 0
        sealed_all = await asyncio.to_thread(_encrypt_rows, all_rows)
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.executemany(
                    "INSERT INTO soul_lines "
                    "   (harness, anchor_sid, line_idx, raw_line, line_hash, prev_hash, "
                    "    codec) "
                    "VALUES ($1, $2, $3, $4, $5, $6, $7) "
                    "ON CONFLICT (harness, anchor_sid, line_idx) DO NOTHING",
                    sealed_all,
                )
                await conn.execute(
                    "INSERT INTO soul_sessions "
                    "   (harness, anchor_sid, source_path, last_line_idx, last_hash) "
                    "VALUES ($1, $2, $3, $4, $5) "
                    "ON CONFLICT (harness, anchor_sid) DO UPDATE "
                    "   SET last_ingested_at = now(), "
                    "       last_line_idx = EXCLUDED.last_line_idx, "
                    "       last_hash = EXCLUDED.last_hash, "
                    "       source_path = EXCLUDED.source_path",
                    harness, anchor_sid, source_paths[-1], idx, prev_hash,
                )
        return len(all_rows)

    async def ingest(self, *, cwd: str | None, job_dir: str | None,
                      root: Path | None = None) -> int:
        """Discover this session's transcript via the same locator identity already
        uses, and ingest it. Returns lines newly ingested, 0 when nothing is found or
        nothing changed."""
        for adapter in self._adapters:
            locator = adapter.discover(cwd=cwd, job_dir=job_dir, root=root)
            if locator is not None:
                harness = getattr(locator, "harness", "claude-code")
                return await self.ingest_path(
                    locator.source_path, locator.anchor_sid, harness=harness,
                )
        return 0

    async def pattern_counts(
        self, anchor_sid: str, pattern: Any, harness: str = _HARNESS,
    ) -> dict[str, int]:
        """How many of a session's lines carry each value of `pattern`'s first group,
        counted from the store alone (hot rows paged, or the cold blob), nothing written
        anywhere. Empty when the store holds no such session."""
        await ensure_dictionaries(self.pool)
        fernet = _LazyFernet()
        counts: dict[str, int] = {}

        def _count(raws: list[bytes]) -> None:
            for raw in raws:
                m = pattern.search(raw)
                if m:
                    key = m.group(1).decode().lower()
                    counts[key] = counts.get(key, 0) + 1

        cold = await self._cold_row(harness, anchor_sid)
        if cold is not None:
            blob = bytes(cold["content_gzip"])
            _count(await asyncio.to_thread(_open_cold, fernet, blob))
            return counts
        i = 0
        while True:
            rows = await self.pool.fetch(
                "SELECT raw_line FROM soul_lines WHERE harness=$1 AND anchor_sid=$2 "
                "AND line_idx >= $3 AND line_idx < $4 ORDER BY line_idx ASC",
                harness, anchor_sid, i, i + _REMATERIALIZE_PAGE_LINES)
            if not rows:
                return counts
            await fernet.ready(bytes(r["raw_line"]) for r in rows)
            _count(await asyncio.to_thread(_open_rows, fernet, rows))
            i += len(rows)

    async def tail_lines(
        self, anchor_sid: str, n: int, harness: str = _HARNESS,
    ) -> list[bytes]:
        """The last `n` raw lines of a session, oldest first, decrypted, read from the
        store alone (hot rows, or the cold blob). Unverified: a tail for READING context,
        never for rematerializing (`rematerialize_to_disk` owns the verified emit)."""
        await ensure_dictionaries(self.pool)
        fernet = _LazyFernet()
        cold = await self._cold_row(harness, anchor_sid)
        if cold is not None:
            blob = bytes(cold["content_gzip"])
            return (await asyncio.to_thread(_open_cold, fernet, blob))[-n:]
        rows = await self.pool.fetch(
            "SELECT raw_line FROM soul_lines WHERE harness=$1 AND anchor_sid=$2 "
            "ORDER BY line_idx DESC LIMIT $3", harness, anchor_sid, n)
        raws = [bytes(r["raw_line"]) for r in rows]
        await fernet.ready(raws)
        return [(open_line(fernet, rl) if is_encrypted(rl) else rl) for rl in reversed(raws)]

    async def stream_lines(
        self, anchor_sid: str, harness: str = _HARNESS,
    ) -> AsyncIterator[tuple[int, bytes]]:
        """Every line of a session as (line_idx, raw line), oldest first, decrypted, read from
        the store alone (hot rows or the cold blob) one line at a time, so a session of tens
        of thousands of lines never sits in memory at once. For READING context, like
        `tail_lines`: a chain that breaks partway ends the stream at the last good line
        rather than raising, since a brief built from what verified is still worth having
        (`rematerialize_to_disk` owns the verified emit)."""
        idx = 0
        try:
            async for line in self._iter_verified_lines(harness, anchor_sid):
                yield idx, line
                idx += 1
        except _ChainBroken:
            return

    async def full_session_id(
        self, anchor_sid: str, harness: str = _HARNESS,
    ) -> str | None:
        """The harness's full session id (the uuid `--resume` needs) for a session the store
        holds, read from the store alone, never from a file on disk. First the recorded
        `source_path` stem when it is longer than the anchor and starts with it; failing
        that (a stub once overwrote the path), the `sessionId` the transcript's own first
        lines carry. None when the store holds no such session or no line names one."""
        row = await self.pool.fetchrow(
            "SELECT source_path FROM soul_sessions WHERE harness=$1 AND anchor_sid=$2",
            harness, anchor_sid)
        if row is None:
            return None
        stem = Path(row["source_path"]).stem
        if len(stem) > len(anchor_sid) and stem.startswith(anchor_sid):
            return stem
        await ensure_dictionaries(self.pool)
        fernet = _LazyFernet()
        cold = await self._cold_row(harness, anchor_sid)
        if cold is not None:
            blob = bytes(cold["content_gzip"])
            raws = (await asyncio.to_thread(_open_cold, fernet, blob))[:50]
        else:
            rows = await self.pool.fetch(
                "SELECT raw_line FROM soul_lines WHERE harness=$1 AND anchor_sid=$2 "
                "AND line_idx < 50 ORDER BY line_idx ASC", harness, anchor_sid)
            await fernet.ready(bytes(r["raw_line"]) for r in rows)
            raws = [(open_line(fernet, rl) if is_encrypted(rl) else rl)
                    for rl in (bytes(r["raw_line"]) for r in rows)]
        for raw in raws:
            try:
                d = json.loads(raw)
            except ValueError:
                continue
            sid = d.get("sessionId") if isinstance(d, dict) else None
            if isinstance(sid, str) and len(sid) > len(anchor_sid) and sid.startswith(anchor_sid):
                return sid
        return None

    async def ensure_ingested(
        self, *, cwd: str | None, job_dir: str | None, root: Path | None = None,
    ) -> str | None:
        """THE MATERIALIZER'S OWN "ENSURE" STEP: discover this session via the same
        adapter `ingest()` uses, ingest whatever is new (idempotent, a no-op past the
        first call), and hand back the `anchor_sid` the caller needs for every store
        query that follows (`resume_diagnostics`, `rematerialize_to_disk`). `ingest()`
        itself only returns a line count, discarding the one thing a caller chaining
        further store calls actually needs. None when no adapter can discover anything
        at this `job_dir`/`cwd` (the session was never anchored on disk at all, a
        genuine absence, not a store miss), distinct from "found and already fully
        ingested" (returns the anchor_sid with 0 new lines, still a real ensure)."""
        for adapter in self._adapters:
            locator = adapter.discover(cwd=cwd, job_dir=job_dir, root=root)
            if locator is not None:
                harness = getattr(locator, "harness", "claude-code")
                if locator.session_id == locator.anchor_sid and await self.pool.fetchval(
                        "SELECT 1 FROM soul_sessions WHERE harness=$1 AND anchor_sid=$2",
                        harness, locator.anchor_sid):
                    # A bare-anchor file (no full session id in its name) is a stub, never
                    # a real harness transcript; the store already holds this session, so
                    # the stub must not overwrite its recorded source or add lines to it.
                    return str(locator.anchor_sid)
                await self.ingest_path(locator.source_path, locator.anchor_sid, harness=harness)
                return str(locator.anchor_sid)
        if (anchor := _anchor_of(job_dir)) and await self.pool.fetchval(
                "SELECT 1 FROM soul_sessions WHERE harness=$1 AND anchor_sid=$2",
                _HARNESS, anchor):
            # The transcript is gone from disk (the harness's own cleanup expires them)
            # but the store holds the session whole: it is the record, so say so.
            return anchor
        return None

    async def resume_diagnostics(
        self, anchor_sid: str, harness: str = _HARNESS,
    ) -> tuple[int, int, int] | None:
        """The STORE's own (compaction_count, tail_bytes, tail_lines): the same triple
        `src.ingest.sessions.resume_diagnostics` computes from a transcript FILE, computed
        here from `soul_lines` instead. The reasoning: check resume_verdict against the
        STORE's own tail measurement, never a disk stat. That is the load-bearing move:
        today's verdict is a measurement of whatever file the hunt happened to land
        on; this makes it a measurement of the SESSION, the only thing it was ever supposed
        to mean. None when nothing has been ingested for this `anchor_sid` (a distinct
        fact from "ingested, zero compactions", which returns `(0, total_bytes, total_lines)`
        same as the file-based function does for a session that never compacted).

        PAGED (same discipline as `verify_chain`/`_stream_verified_write`): a
        300MB-class session's raw content never sits in memory all at once just to answer
        three numbers; each line is measured (a trailing `\\n` counted in, matching how
        the file-based reader counts each line it iterates) and discarded before the next
        page is fetched.

        `harness` (the fourth `_HARNESS` occurrence, worse than its five siblings in
        soul_store.py: this one took no override at all): defaults to
        'claude-code' for backward compatibility, same as `verify_chain`'s own note.

        READS THROUGH THE COLD TIER: a session folded into `soul_lines_cold` has no
        `soul_lines` rows left to page through; its whole decompressed content is
        measured in one pass instead (`_accumulate_resume_diagnostics`, the SAME
        accounting the hot loop below uses per page, so a folded session's diagnostics
        are identical to what they were the day before the fold)."""
        # DECRYPTS BEFORE MEASURING: this counts BYTES of the real
        # transcript content, a plaintext byte count, never ciphertext's own length
        # (Fernet's fixed per-token overhead would silently inflate every measurement
        # here if this read the stored bytes as-is). Not one of the three functions
        # `_iter_verified_lines` folds (this one measures, never verifies a chain or
        # returns content to a caller); encryption still has to reach it, the same
        # way it reaches every other raw_line/content_gzip read in this file.
        await ensure_dictionaries(self.pool)
        fernet = _LazyFernet()
        cold = await self._cold_row(harness, anchor_sid)
        if cold is not None:
            cold_blob = bytes(cold["content_gzip"])
            lines = await asyncio.to_thread(_open_cold, fernet, cold_blob)
            if not lines:
                return None
            total, count, lines_total, lb, ll = _accumulate_resume_diagnostics(
                lines, 0, 0, 0, None, None)
            tail_bytes = total - lb if lb is not None else total
            tail_lines = lines_total - ll if ll is not None else lines_total
            return count, tail_bytes, tail_lines
        total = 0
        count = 0
        lines_total = 0
        last_boundary_bytes: int | None = None
        last_boundary_lines: int | None = None
        seen_any = False
        i = 0
        while True:
            rows = await self.pool.fetch(
                "SELECT raw_line FROM soul_lines WHERE harness=$1 AND anchor_sid=$2 "
                "AND line_idx >= $3 AND line_idx < $4 ORDER BY line_idx ASC",
                harness, anchor_sid, i, i + _REMATERIALIZE_PAGE_LINES)
            if not rows:
                break
            seen_any = True
            await fernet.ready(bytes(row["raw_line"]) for row in rows)
            raws = await asyncio.to_thread(_open_rows, fernet, rows)
            total, count, lines_total, last_boundary_bytes, last_boundary_lines = (
                _accumulate_resume_diagnostics(
                    raws, total, count, lines_total, last_boundary_bytes, last_boundary_lines))
            i += len(rows)
        if not seen_any:
            return None
        tail_bytes = total - last_boundary_bytes if last_boundary_bytes is not None else total
        tail_lines = (lines_total - last_boundary_lines if last_boundary_lines is not None
                      else lines_total)
        return count, tail_bytes, tail_lines

    async def _cold_row(self, harness: str, anchor_sid: str) -> asyncpg.Record | None:
        """The one place every read-through consumer below checks the cold tier: a
        session either has this row (folded, `soul_lines` rows gone) or it doesn't (hot,
        read `soul_lines` directly); never both, by construction of `fold_to_cold_tier`'s
        own single transaction."""
        return await self.pool.fetchrow(
            "SELECT content_gzip, last_hash, line_count FROM soul_lines_cold "
            "WHERE harness=$1 AND anchor_sid=$2", harness, anchor_sid)

    async def _iter_verified_lines(
        self, harness: str, anchor_sid: str,
    ) -> AsyncIterator[bytes]:
        """THE ONE READ-THROUGH, CHAIN-VERIFYING PRIMITIVE. This consolidates what
        used to be three copies of "hot-paged-SELECT-or-cold-decompress, verify the
        chain" into one, before encryption lands: a wrong or rotated-out key needs ONE
        consistent place to raise, not three. Yields nothing (an empty generator) when
        neither tier holds anything for this session, indistinguishable from a
        zero-iteration loop, matching every caller's own "not ingested" case. A genuine
        break, a hot gap, a hash mismatch, a corrupt cold blob, raises `_ChainBroken`,
        carrying the exact `{"error", "verified_through"}` shape every caller already
        returned before this change; each of the three (now two, after this
        consolidation) wrapper methods below catches it and maps it onto its own
        pre-existing external contract, so nothing downstream learns a new error shape.

        COLD: DECRYPT the whole blob first, THEN decompress (encrypt-after-gzip at
        fold time: compression works far better on plaintext than on ciphertext, so
        `fold_to_cold_tier` compresses first and wraps the compressed result in ONE
        Fernet call; this mirrors that in reverse), recompute the whole chain via
        `_hash_rows` over the plaintext and compare against `last_hash` (the cold
        tier's own single-comparison law `verify_chain` already established) before
        yielding anything. `_all_raw_lines`'s own COLD branch never did this
        verification before this change (it trusted the stored blob outright); this is
        the one place this consolidation deliberately widens behavior beyond
        "identical on every path", disclosed here, not silent, and only observable on
        an already-corrupt blob, the case nothing before this ever exercised in
        practice or in this file's own tests.

        HOT: pages through `soul_lines` at `_REMATERIALIZE_PAGE_LINES` a page, the
        same page size `_stream_verified_write` already used, so a caller that also
        streams rather than collects pays no new memory cost from this fold. Each
        row's `raw_line` is DECRYPTED before the chain-hash check (`line_hash` was
        computed over PLAINTEXT at write time, see `_encrypt_rows`'s own docstring) and
        before yielding.

        ENCRYPTION AT REST: a wrong or rotated-out key raises
        `cryptography.fernet.InvalidToken` on decrypt, caught here and reported as a
        NAMED `_ChainBroken` receipt, the same honest shape a hash mismatch already
        gets, never a raw traceback surfacing three call sites deep."""
        await ensure_dictionaries(self.pool)
        fernet = _LazyFernet()
        cold = await self._cold_row(harness, anchor_sid)
        if cold is not None:
            cold_blob = bytes(cold["content_gzip"])
            if is_encrypted(cold_blob):
                try:
                    lines_cold = await asyncio.to_thread(_open_cold, fernet, cold_blob)
                except InvalidToken:
                    raise _ChainBroken({
                        "error": "cold tier decryption failed: no configured key opens "
                                 "this blob (wrong or rotated-out key)",
                        "verified_through": -1}) from None
            else:
                try:
                    # legacy plaintext, pre-migration
                    lines_cold = await asyncio.to_thread(_cold_lines, cold_blob)
                except (OSError, EOFError):
                    # NEITHER a Fernet token NOR valid gzip: genuinely corrupted, not a
                    # legacy row this fallback was ever meant to explain away (the gAAAA
                    # prefix check is a heuristic, not proof); the same honest
                    # _ChainBroken every other corruption already gets, never an
                    # unhandled gzip traceback.
                    raise _ChainBroken({
                        "error": "cold tier chain broken: the stored blob is neither a "
                                 "valid Fernet token nor valid gzip (corrupted)",
                        "verified_through": -1}) from None
            if not lines_cold:
                return
            _, _, final_hash = await asyncio.to_thread(
                _hash_rows, harness, anchor_sid, lines_cold, 0, None)
            if final_hash != cold["last_hash"]:
                raise _ChainBroken({
                    "error": "cold tier chain broken: the recomputed hash does not "
                             "match the hash recorded at fold time (corrupted or "
                             "tampered)", "verified_through": -1})
            for line in lines_cold:
                yield line
            return
        expected_prev: str | None = None
        i = 0
        while True:
            rows = await self.pool.fetch(
                "SELECT line_idx, raw_line, line_hash, prev_hash FROM soul_lines "
                "WHERE harness=$1 AND anchor_sid=$2 AND line_idx >= $3 AND line_idx < $4 "
                "ORDER BY line_idx ASC",
                harness, anchor_sid, i, i + _REMATERIALIZE_PAGE_LINES)
            if not rows:
                return
            await fernet.ready(bytes(row["raw_line"]) for row in rows)
            for row in rows:
                if i % 32 == 0:
                    await asyncio.sleep(0)      # a page of long lines takes 400 ms to open
                if row["line_idx"] != i:
                    raise _ChainBroken({
                        "error": f"chain broken: a GAP at line_idx {i} (expected "
                                 f"{i}, found {row['line_idx']})",
                        "verified_through": i - 1})
                if row["prev_hash"] != expected_prev:
                    raise _ChainBroken({
                        "error": f"chain broken at line {i}: prev_hash does not "
                                 "match the prior line's own hash",
                        "verified_through": i - 1})
                raw = bytes(row["raw_line"])
                if is_encrypted(raw):
                    try:
                        plaintext = open_line(fernet, raw)
                    except InvalidToken:
                        raise _ChainBroken({
                            "error": f"decryption failed at line {i}: no configured key "
                                     "opens this row (wrong or rotated-out key)",
                            "verified_through": i - 1}) from None
                else:
                    plaintext = raw  # legacy plaintext, pre-migration
                if _chain_hash(row["prev_hash"], plaintext) != row["line_hash"]:
                    raise _ChainBroken({
                        "error": f"chain broken at line {i}: stored hash does not "
                                 "match its own content (tampered or corrupted)",
                        "verified_through": i - 1})
                expected_prev = row["line_hash"]
                yield plaintext
                i += 1

    async def _all_raw_lines(self, harness: str, anchor_sid: str) -> list[bytes] | None:
        """Every raw line for `anchor_sid`, in order, hot or cold, chain-verified via
        `_iter_verified_lines`: the ONE read-through primitive `re_materialize`/
        `raw_lines`/`mining_view` share, so "read through both tiers without knowing
        which you hit" is true by construction rather than three separate copies of
        the same if-cold-else-hot branch agreeing by convention. None when neither
        tier holds anything for this session, OR when the chain doesn't verify
        (`_ChainBroken` maps to None here: this function's own contract has never had
        a distinct "corrupt" outcome to report, so a break is folded into the same
        "nothing usable" answer "not ingested" already meant), matching every one of
        those three callers' own contract; a cold row is never empty by construction
        (`fold_to_cold_tier` refuses an empty session), so this never returns `[]`
        either, same as the hot-tier read already promised."""
        lines: list[bytes] = []
        try:
            async for line in self._iter_verified_lines(harness, anchor_sid):
                lines.append(line)
        except _ChainBroken:
            return None
        return lines or None

    async def _last_ingested_at(self, harness: str, anchor_sid: str) -> datetime | None:
        """One indexed row lookup: the cheap half of the spend gate, same shape
        transcript_store.py's own `_freshness` uses against `harness_sessions`."""
        return await self.pool.fetchval(  # type: ignore[no-any-return]
            "SELECT last_ingested_at FROM soul_sessions WHERE harness=$1 AND anchor_sid=$2",
            harness, anchor_sid)

    async def backfill(
        self, *, adapters: list[HarnessAdapter] | None = None,
        root: Path | None = None, limit_per_adapter: int = 0,
    ) -> dict[str, int]:
        """The periodic sweep: eat every session file on disk into the store, lines
        newly ingested (piece 1). Reuses each HarnessAdapter's own
        `enumerate()` walk, the SAME file discovery transcript_store.py's sibling
        backfill already trusts; no second file-walker.

        DEFAULTS TO CLAUDE-CODE ONLY, never `self._adapters`' full set: piece 1's own
        scope line ("Crush is SQLite-backed with no line-oriented raw concept... out of
        scope here on purpose") is load-bearing here, not cosmetic. `ingest_path` raw-
        byte-splits its source on `\\n`, which would silently mangle a crush.db's binary
        content into garbage "lines" rather than erroring. Confirmed live while testing
        this sweep: CrushSqliteAdapter.enumerate() IGNORES `root` entirely (walks
        projects.json's registered cwds and the fixed seat-office path regardless of what
        `root` is passed); a caller has no way to sandbox it away by scoping `root`, so
        the exclusion has to happen here, at the adapter-selection level, not by trusting
        `root` to contain the blast radius. Pass `adapters=` explicitly to widen this once
        a piece 2/3 verbatim strategy for DSH/Crush actually exists.

        INCREMENTAL BY A STAT-ONLY SPEND GATE, same law as the sibling store (the
        one-switch-one-cost rule): a session whose source mtime is no newer
        than this store's own `last_ingested_at` costs one stat plus one indexed row lookup
        and is never opened; a quiet fleet's steady-state sweep does no file IO beyond
        that. `ingest_path` itself is separately idempotent/resumable (last_line_idx/
        last_hash), so a file that DID change only pays for the lines actually new, never
        a full re-hash; this gate exists purely to skip the `Path.read_bytes()` call
        the resumable path would otherwise still pay for on every untouched file.

        One bad session must not abort the sweep (matches TranscriptStore.backfill's own
        per-session try/except): a single malformed or vanished file logs nothing here
        (fire-and-forget from a cron tick) and is retried next tick. `limit_per_adapter`
        caps each adapter's sweep (0 = unlimited) so a first run over 2,000+ files does
        not hog one tick. The interrupted-backfill case this behavior was built for is
        exactly this: resumable across many ticks by construction, never a special
        case. Returns per-adapter counts of SESSIONS touched (not lines): the same shape
        TranscriptStore.backfill() returns, so a caller summing both stays simple."""
        counts: dict[str, int] = {}
        for adapter in (adapters if adapters is not None else self._claude_code_adapters()):
            sessions = 0
            for locator in adapter.enumerate(root=root):
                try:
                    mtime = _path_mtime(Path(locator.source_path))
                    if mtime is None:
                        continue  # vanished between discovery and here, skip, not an error
                    harness = getattr(locator, "harness", "claude-code")
                    last = await self._last_ingested_at(harness, locator.anchor_sid)
                    if last is not None and mtime <= last:
                        continue  # unchanged since our own last ingest, stat + lookup only
                    new = await self.ingest_path(
                        locator.source_path, locator.anchor_sid, harness=harness)
                    if new:
                        sessions += 1
                except Exception:  # noqa: BLE001 (one bad session must not abort the sweep)
                    continue
                if limit_per_adapter and sessions >= limit_per_adapter:
                    break
            counts[adapter.name] = sessions
        return counts

    async def verify_chain(self, anchor_sid: str, harness: str = _HARNESS) -> bool:
        """Re-walk every stored line and recompute the chain from scratch: the honest
        check, never trusting a stored line_hash in isolation. False on the first gap or
        mismatch; True (including vacuously, on zero rows) otherwise. `harness`: a fix
        for a real bug found live, where `ingest_path`/`splice_sources` already accept
        and store a real harness, but this read-back function defaulted to the module
        constant regardless, so a spliced DSH/Crush anchor_sid would report "nothing
        ingested" against a session genuinely fully stored. Defaults to 'claude-code'
        for backward compatibility with every existing caller.

        PAGED: reads `soul_lines` `_REMATERIALIZE_PAGE_LINES`
        rows at a time by `line_idx` range (the same index `soul_lines`' own PK already
        gives this query for free) rather than one `fetch()` of every row, since a
        300MB-class session's raw content should never sit in memory all at once just
        to answer a yes/no.

        THE COLD TIER'S OWN VERSION OF THIS LAW: a folded session has no
        per-line hashes left to re-walk; `last_hash` (the chain's own final link,
        captured before the fold) is the one thing left to check the RECOMPUTED chain
        against. Same "never trust a stored hash in isolation" discipline, collapsed to a
        single comparison since there is only one hash left to compare.

        DECRYPTS BEFORE COMPARING: `line_hash`/`last_hash` were always
        computed over PLAINTEXT; without decrypting first this would report `False` for
        every session, encrypted correctly or not, not one of the two DISTINCT true
        failures it exists to catch. A decrypt failure (wrong/rotated-out key) is itself
        reported as `False`: this function's own honest-boolean contract has no room
        for a third, separate "can't tell" outcome; `_iter_verified_lines`'s own
        `_ChainBroken` receipt is where that distinction actually lives."""
        await ensure_dictionaries(self.pool)
        fernet = _LazyFernet()
        cold = await self._cold_row(harness, anchor_sid)
        if cold is not None:
            cold_blob = bytes(cold["content_gzip"])
            try:
                lines = await asyncio.to_thread(_open_cold, fernet, cold_blob)
            except (InvalidToken, OSError, EOFError):
                return False  # no key opens it, or neither sealed nor valid gzip: corrupted
            if not lines:
                return True  # vacuous, same as the hot-tier read's zero-rows case
            _, _, final_hash = await asyncio.to_thread(
                _hash_rows, harness, anchor_sid, lines, 0, None)
            return bool(final_hash == cold["last_hash"])
        expected_prev: str | None = None
        i = 0
        while True:
            rows = await self.pool.fetch(
                "SELECT line_idx, raw_line, line_hash, prev_hash FROM soul_lines "
                "WHERE harness=$1 AND anchor_sid=$2 AND line_idx >= $3 AND line_idx < $4 "
                "ORDER BY line_idx ASC",
                harness, anchor_sid, i, i + _REMATERIALIZE_PAGE_LINES)
            if not rows:
                return True
            await fernet.ready(bytes(row["raw_line"]) for row in rows)
            for row in rows:
                if row["line_idx"] != i:
                    return False  # a gap in the sequence
                if row["prev_hash"] != expected_prev:
                    return False
                raw = bytes(row["raw_line"])
                if is_encrypted(raw):
                    try:
                        plaintext = open_line(fernet, raw)
                    except InvalidToken:
                        return False
                else:
                    plaintext = raw  # legacy plaintext, pre-migration
                if _chain_hash(row["prev_hash"], plaintext) != row["line_hash"]:
                    return False
                expected_prev = row["line_hash"]
                i += 1

    async def re_materialize(self, anchor_sid: str, harness: str = _HARNESS) -> str | None:
        """PIECE 2'S SMALLEST HALF, and piece 1's own acceptance test: reconstruct the
        transcript from stored lines alone, byte-for-byte reconstructable from the
        store, no read of the source file. None when nothing has been ingested for this
        session. Callers wanting the newline-joined text (mod a possible trailing
        newline the source may or may not have carried) get exactly that. Decodes the
        stored raw bytes (0052) to `str` at this boundary: `errors='replace'` only ever
        matters for a genuinely non-UTF-8 source, never for the NUL-byte class this
        module exists to survive (NUL is valid UTF-8). `harness`:
        defaults to 'claude-code' for backward compatibility, see `verify_chain`'s own
        note. READS THROUGH THE COLD TIER via `_all_raw_lines`."""
        lines = await self._all_raw_lines(harness, anchor_sid)
        if lines is None:
            return None
        return "\n".join(line.decode("utf-8", errors="replace") for line in lines)

    async def raw_lines(self, anchor_sid: str, harness: str = _HARNESS) -> list[str] | None:
        """The stored lines as a plain list, in order: the SAME shape
        `Path.read_text().splitlines()` gives the disk-based miner, so a lines-consuming
        function (distill/models_in, in src.ingest.sessions) works unchanged whether its
        input came from a file or from here. None when nothing has been ingested (never
        an empty list: the two are different facts, 'not ingested' vs 'ingested,
        genuinely empty', though the latter can't happen since ingest_path only ever
        writes a session that had at least one line). Decodes the stored raw bytes (0052)
        to `str` at this boundary, same as `re_materialize`. `harness`:
        defaults to 'claude-code' for backward compatibility, see `verify_chain`'s own
        note. READS THROUGH THE COLD TIER via `_all_raw_lines`."""
        lines = await self._all_raw_lines(harness, anchor_sid)
        if lines is None:
            return None
        return [line.decode("utf-8", errors="replace") for line in lines]

    async def mining_view(
        self, anchor_sid: str, harness: str = _HARNESS,
    ) -> list[dict[str, Any]] | None:
        """THE MINING VIEW (piece 3): soul_lines projected into
        a mineable per-turn shape, {session, turn_index, role, text, tool_calls}, so a
        miner reads the STORE, never re-parsing raw JSONL by hand. None when nothing has
        been ingested for this session.

        Skips sidechain/meta/compaction-summary lines and anything that isn't a user/
        assistant turn, the same discipline distill() (src.ingest.sessions) already
        applies for its own text extraction, moved here to the projection
        layer so OTHER miners (closure, decision) get it for free instead of each
        re-implementing the same filter. `text` joins every text block (assistant) or
        the raw string content (user); `tool_calls` is `[{"name", "input"}, ...]` for
        every tool_use block on that turn, `[]` when none. `harness`:
        defaults to 'claude-code' for backward compatibility, see `verify_chain`'s own
        note. READS THROUGH THE COLD TIER via `_all_raw_lines`."""
        lines = await self._all_raw_lines(harness, anchor_sid)
        if lines is None:
            return None
        out: list[dict[str, Any]] = []
        for line_idx, raw_line in enumerate(lines):
            try:
                d = json.loads(raw_line)
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
            if not isinstance(d, dict) or d.get("isSidechain") or d.get("isMeta"):
                continue
            role = d.get("type")
            if role not in ("user", "assistant") or d.get("isCompactSummary"):
                continue
            content = (d.get("message") or {}).get("content")
            text_parts: list[str] = []
            tool_calls: list[dict[str, Any]] = []
            if isinstance(content, str):
                if content.strip():
                    text_parts.append(content)
            elif isinstance(content, list):
                for block in content:
                    if not isinstance(block, dict):
                        continue
                    btype = block.get("type")
                    if btype == "text" and block.get("text"):
                        text_parts.append(block["text"])
                    elif btype == "tool_use":
                        tool_calls.append({"name": block.get("name"),
                                           "input": block.get("input")})
            out.append({
                "session": anchor_sid, "turn_index": line_idx, "role": role,
                "text": "\n".join(text_parts), "tool_calls": tool_calls,
            })
        return out

    async def _verified_lines(
        self, anchor_sid: str, harness: str = _HARNESS,
    ) -> tuple[list[bytes] | None, dict[str, Any] | None]:
        """Walk `_iter_verified_lines`, collecting: a break is a NAMED state (the
        second element), never a silent partial result. Returns (lines, None) on a
        clean chain, (None, break_receipt) on the first gap/mismatch, (None, None)
        when nothing was ever ingested for this session: three distinct outcomes,
        never conflated. Raw bytes (0052): `rematerialize_to_disk`'s own byte-exact
        promise starts here. `harness`: defaults to 'claude-code'
        for backward compatibility, see `verify_chain`'s own note.

        KEPT WHOLE-FILE ON PURPOSE, alongside the streamed `_stream_verified_write`
        below (a later streaming rewrite of the original whole-file version, prompted
        by the 307MB question): a SEEK (`rematerialize_to_disk`'s own `upto=`) needs to
        know where to STOP before it can decide whether the tail was withheld, genuinely
        a two-pass question the streamed one-pass writer doesn't answer for free, and
        reconciling that properly is real future work, not a same-night rewrite. The
        default path (`upto=None`, every real resume call) never reaches this; it uses
        the streamed writer, at full 307MB-scale memory savings. Only an explicit seek
        (a controlled, human-supervised repair operation, never the hot resume path)
        pays the whole-file cost this function still carries."""
        lines: list[bytes] = []
        try:
            async for line in self._iter_verified_lines(harness, anchor_sid):
                lines.append(line)
        except _ChainBroken as exc:
            return None, exc.receipt
        if not lines:
            return None, None
        return lines, None

    async def _stream_verified_write(
        self, anchor_sid: str, target: Path, harness: str = _HARNESS,
    ) -> dict[str, Any]:
        """Walk `_iter_verified_lines`, writing each verified line straight to a temp
        file next to `target`: never holding the reconstructed content in memory
        (the old whole-file join measured another ~888MB peak RSS on top of
        ingest's own, on a real 307MB session). A break is a NAMED receipt
        (`{"error": ..., "verified_through": N}`) and NOTHING lands at `target`: the
        temp file is discarded, never renamed, on the first gap/mismatch or on zero
        lines ever yielded. Only a fully clean pass gets the atomic rename onto
        `target`. `harness` (the same parity fix `verify_chain`
        carries): defaults to 'claude-code' for backward compatibility."""
        f = None
        tmp: Path | None = None
        hasher = hashlib.sha256()
        n_lines = 0
        try:
            async for line in self._iter_verified_lines(harness, anchor_sid):
                if f is None:
                    f, tmp = _open_tmp_writer(target)
                chunk = line + b"\n"
                f.write(chunk)
                hasher.update(chunk)
                n_lines += 1
        except _ChainBroken as exc:
            if f is not None:
                _discard_tmp(f, tmp)  # type: ignore[arg-type]
            return exc.receipt
        if n_lines == 0:
            return {"error": f"no soul_lines ingested for {anchor_sid!r}: nothing to "
                             "materialize"}
        _finalize_tmp(f, tmp, target)  # type: ignore[arg-type]
        return {"written": str(target), "lines": n_lines, "sha256": hasher.hexdigest()}

    async def rematerialize_to_disk(
        self, anchor_sid: str, *, dest: str | None = None, force: bool = False,
        upto: str | None = None, confess: bool = True, harness: str = _HARNESS,
    ) -> dict[str, Any]:
        """PIECE 2: write a session's transcript back to disk, byte-for-byte, from
        soul_lines alone. This is the acceptance test a soul store stands or falls on,
        made durable rather than in-memory-only (re_materialize's own job, unchanged).

        STREAMS the verify-and-write (`_stream_verified_write`, prompted by the 307MB
        question) rather than collecting every line in memory first: a break is still a
        NAMED state in the receipt (`{"error": ..., "verified_through": N}`) and NOTHING
        is written at `target`. This is never a silently truncated file that LOOKS
        complete, now guaranteed by writing to a temp file and only renaming it onto
        `target` on a fully clean pass, instead of by simply not calling `_write_dest`
        until the whole content was already assembled. SAME RETURN SHAPE, SAME
        SIGNATURE as before: every existing resume-materializing caller needs no
        changes.

        `dest` defaults to this session's own recorded source_path (soul_sessions), the
        harness's OWN projects-slug convention, so `claude --resume` on a host that never
        had the original file finds the reconstruction in the exact place a live session
        would have written it.

        REFUSES to overwrite a LIVE transcript: if `dest` already exists and its mtime is
        newer than this session's last_ingested_at, something has written to it more
        recently than what the store knows about (the file's own mtime works as a lease:
        a live process still appending to it keeps moving it forward), so writing over
        it would clobber content the store never saw. `force=True` skips this guard.

        `upto` follows the principle that the store eats whole transcripts, and any
        resume point should be able to be spawned, defaulting to the latest. It SEEKS to
        a specific `user`/`assistant` entry's own `uuid`, the ONLY valid seek targets
        (`_addressable_entries`), deliberately narrower than the full uuid-bearing chain
        `verify_jsonl_chain_boundary` walks (`_chain_linked_entries`): a caller must
        never land a resume on a hook-injected `attachment` line, even though such a
        line is a real chain link. None (default) emits the full latest chain,
        unchanged. Given, emits a genuine byte-exact PREFIX through that entry, and
        REFUSES (an error dict, nothing written) when `upto` matches no addressable
        line, never a silent full-chain fallback.

        `confess` (default True, no effect when `upto` is None or already the true
        latest): a seek that excludes real, later content is honest only if it SAYS so,
        the same "mark, never pick a winner" grammar applied here as "never let a
        resumed session believe it is whole when it was seeked." Appends ONE synthetic
        `type":"user"` entry (`isMeta: true`, the same marker real hook-injected content
        already uses, so osiris's own mining/rendering skips it as it already skips
        other isMeta lines) naming the seek point and how many later entries were
        withheld, never silent, never a fabricated compaction (osiris does not invent
        what the model itself never summarized). VERIFIED against a live Claude Code
        resume, on an authorized probe run against disposable content: the harness
        accepts this exact confession shape without error, and a resumed session reads it
        honestly rather than believing itself whole. Pass confess=False for a caller
        that wants the bare prefix with no injected line. `harness`: defaults to
        'claude-code' for backward compatibility, see `verify_chain`'s own note."""
        row = await self.pool.fetchrow(
            "SELECT source_path, last_ingested_at FROM soul_sessions "
            "WHERE harness=$1 AND anchor_sid=$2", harness, anchor_sid)
        if row is None:
            return {"error": f"no soul_lines ingested for {anchor_sid!r}: nothing to "
                             "materialize"}
        target = Path(dest) if dest is not None else Path(row["source_path"])
        if not force:
            existing_mtime = _path_mtime(target)
            if existing_mtime is not None and existing_mtime > row["last_ingested_at"]:
                return {
                    "error": "refused: a LIVE transcript exists at the target",
                    "target": str(target),
                    "target_mtime": existing_mtime.isoformat(),
                    "last_ingested_at": row["last_ingested_at"].isoformat(),
                    "note": "the file was modified more recently than the store's last "
                            "ingest: writing over it would clobber content the store "
                            "never saw. Pass force=True to override.",
                }
            if (upto is None and existing_mtime is not None
                    and str(target) == str(row["source_path"])):
                # THE RECORD IS ALREADY HERE: osiris should already have a copy of the
                # latest transcript to resume from. The target IS the very file this
                # session was last ingested FROM, and the guard above just proved
                # nothing touched it since. Re-emitting it byte-for-byte is a 300MB
                # no-op at best; at worst a caller read the write's absence as "no
                # record at the spawn cwd" and fell back to a STALE copy in another
                # location. This is a real failure mode seen in practice: the primary
                # location held the full 15.9MB record, a secondary location held a
                # 1.8MB partial, and every resume attempt refused here and spawned at
                # the partial. A named success, never an error: `unchanged` tells the
                # caller the record is at `target` right now.
                return {"written": str(target), "unchanged": True,
                        "note": "target is this session's own last-ingested source: "
                                "the store holds nothing newer to emit"}
        if upto is None:
            # THE FAST PATH, unconditionally: every real resume call reaches here with
            # no seek, and gets the streamed writer at full 307MB-scale memory
            # savings, never the whole-file join below.
            return await self._stream_verified_write(anchor_sid, target, harness)
        # A SEEK, genuinely two-pass by nature (need to know where to stop before
        # deciding whether the tail was withheld): the whole-file `_verified_lines`
        # path, unchanged from before the streaming rewrite. See `_verified_lines`'s
        # own docstring for why this stays whole-file rather than being streamed too.
        lines, broken = await self._verified_lines(anchor_sid, harness)
        if broken is not None:
            return broken
        if lines is None:
            return {"error": f"no soul_lines ingested for {anchor_sid!r}: nothing to "
                             "materialize"}
        addressable = _addressable_entries(lines)
        match = next(((i, u, p) for i, u, p in addressable if u == upto), None)
        if match is None:
            return {"error": f"upto={upto!r} matches no user/assistant entry in "
                             f"{anchor_sid!r}'s stored chain, refusing to guess"}
        match_idx = match[0]
        withheld = len(lines) - (match_idx + 1)
        lines = lines[: match_idx + 1]
        seek_entry: dict[str, Any] | None = None
        if withheld > 0:
            seek_entry = json.loads(lines[match_idx])
        content = b"\n".join(lines) + b"\n"
        if withheld > 0 and confess and seek_entry is not None:
            confession = _confession_line(seek_entry, withheld)
            content += confession + b"\n"
        _write_dest(target, content)
        return {
            "written": str(target), "lines": len(lines),
            "sha256": hashlib.sha256(content).hexdigest(),
            "seek": upto, "withheld_entries": withheld,
        }

    async def fold_to_cold_tier(
        self, anchor_sid: str, harness: str = _HARNESS,
    ) -> dict[str, Any]:
        """FOLD ONE SESSION INTO THE COLD TIER, following the standing rule that memory
        gets tiers, not deletion: compress every `soul_lines` row for this session into
        one `soul_lines_cold` row (same content, byte-identical to what
        `_stream_verified_write` would have written, a fraction of the storage), then
        delete the per-line rows.

        REFUSES a broken chain (a paged re-walk, the exact discipline `verify_chain`/
        `_stream_verified_write` already hold) rather than folding content that cannot
        be trusted; nothing is deleted on a refusal, the same "NOTHING lands/nothing is
        destroyed on the first gap/mismatch" law those two already keep.

        ATOMIC: the insert into `soul_lines_cold` and the delete from `soul_lines`
        happen in ONE transaction (`_checkpoint`'s own "a process death between two
        writes must never orphan one" law, extended here); a crash mid-fold leaves the
        session exactly as it was before: hot, never half-migrated, never visible as
        cold with its hot rows still present either.

        A session already cold, or never ingested at all, is a named no-op, never an
        error: `fold_cold_tier_batch`'s own per-session loop treats both the same as a
        clean fold, nothing left to do here."""
        await ensure_dictionaries(self.pool)
        already = await self._cold_row(harness, anchor_sid)
        if already is not None:
            return {"anchor_sid": anchor_sid, "folded": False, "note": "already cold"}
        # NOT lazy, unlike the read-only sibling functions above: this one both
        # decrypts every hot row unconditionally AND re-encrypts the folded cold
        # blob, so it genuinely needs a working key to do anything at all (THE
        # FIRST KEY MUST COME FROM THE NORMAL CLI). It returns the
        # SAME named-receipt shape ("folded": False, "error": ...) every other
        # refusal in this function already uses, never an uncaught raise.
        try:
            fernet = await asyncio.to_thread(get_soul_fernet)
        except SoulKeyMissing as exc:
            return {"anchor_sid": anchor_sid, "folded": False,
                    "error": f"no soul-store encryption key configured: refusing to "
                             f"fold without one (run `osiris soul-key init`): {exc}"}
        expected_prev: str | None = None
        i = 0
        total_bytes = 0
        parts: list[bytes] = []
        while True:
            rows = await self.pool.fetch(
                "SELECT line_idx, raw_line, line_hash, prev_hash FROM soul_lines "
                "WHERE harness=$1 AND anchor_sid=$2 AND line_idx >= $3 AND line_idx < $4 "
                "ORDER BY line_idx ASC",
                harness, anchor_sid, i, i + _REMATERIALIZE_PAGE_LINES)
            if not rows:
                break
            for row in rows:
                if row["line_idx"] != i or row["prev_hash"] != expected_prev:
                    return {"anchor_sid": anchor_sid, "folded": False,
                            "error": f"chain broken at line {i}: refusing to fold "
                                     "content that cannot be verified",
                            "verified_through": i - 1}
                try:
                    raw = open_line(fernet, bytes(row["raw_line"]))
                except InvalidToken:
                    return {"anchor_sid": anchor_sid, "folded": False,
                            "error": f"decryption failed at line {i}: no configured "
                                     "key opens this row (wrong or rotated-out key), "
                                     "refusing to fold content that cannot be verified",
                            "verified_through": i - 1}
                if _chain_hash(row["prev_hash"], raw) != row["line_hash"]:
                    return {"anchor_sid": anchor_sid, "folded": False,
                            "error": f"chain broken at line {i}: refusing to fold "
                                     "content that cannot be verified",
                            "verified_through": i - 1}
                parts.append(raw + b"\n")
                total_bytes += len(raw) + 1
                expected_prev = row["line_hash"]
                i += 1
        if i == 0:
            return {"anchor_sid": anchor_sid, "folded": False, "note": "nothing ingested"}
        # ENCRYPT-AFTER-GZIP: compression works far better on
        # plaintext than on ciphertext, so the whole session compresses first, and the
        # RESULT is wrapped in ONE Fernet call, one cipher operation per fold, not per
        # line, since a cold row is already a single unit. `_iter_verified_lines`'s own
        # cold branch reverses this exact order on read (decrypt, then decompress).
        # In a side thread: a large session takes seconds to compress.
        compressed = await asyncio.to_thread(
            lambda: fernet.encrypt(gzip.compress(b"".join(parts))))
        async with self.pool.acquire() as conn:
            async with conn.transaction():
                await conn.execute(
                    "INSERT INTO soul_lines_cold "
                    "  (harness, anchor_sid, line_count, total_bytes, last_hash, "
                    "   content_gzip) "
                    "VALUES ($1, $2, $3, $4, $5, $6)",
                    harness, anchor_sid, i, total_bytes, expected_prev, compressed)
                await conn.execute(
                    "DELETE FROM soul_lines WHERE harness=$1 AND anchor_sid=$2",
                    harness, anchor_sid)
        return {"anchor_sid": anchor_sid, "folded": True, "line_count": i,
                "total_bytes": total_bytes, "compressed_bytes": len(compressed)}

    async def cold_eligible_sessions(
        self, *, idle_days: int = 30, limit: int = 20, harness: str = _HARNESS,
    ) -> list[str]:
        """anchor_sids ready to fold: `soul_sessions.last_ingested_at` older than
        `idle_days`, the "unread for 30 days" signal, since a live session's own
        ingest keeps moving `last_ingested_at` forward every time it's appended to, the
        same freshness proxy `backfill`'s own spend gate already trusts (never touched
        in N days IS unread for N days, for a store whose only writer is ingestion
        itself), and not already cold. Bounded by `limit` so one heartbeat tick folds a
        handful, never a whole backlog in one pass."""
        cutoff = datetime.now(UTC) - timedelta(days=idle_days)
        rows = await self.pool.fetch(
            "SELECT s.anchor_sid FROM soul_sessions s "
            "WHERE s.harness=$1 AND s.last_ingested_at < $2 "
            "AND NOT EXISTS (SELECT 1 FROM soul_lines_cold c "
            "                WHERE c.harness=s.harness AND c.anchor_sid=s.anchor_sid) "
            "ORDER BY s.last_ingested_at ASC LIMIT $3",
            harness, cutoff, limit)
        return [r["anchor_sid"] for r in rows]

    async def fold_cold_tier_batch(
        self, *, idle_days: int = 30, limit: int = 20, harness: str = _HARNESS,
    ) -> dict[str, Any]:
        """The heartbeat's own entrypoint: fold up to `limit` eligible sessions in one
        tick. One bad session must not abort the batch (`backfill`'s own per-session
        try/except law); its own error rides in the receipt, the batch continues."""
        candidates = await self.cold_eligible_sessions(
            idle_days=idle_days, limit=limit, harness=harness)
        folded: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        for anchor_sid in candidates:
            try:
                result = await self.fold_to_cold_tier(anchor_sid, harness=harness)
            except Exception as exc:  # noqa: BLE001 (one bad session must not abort the batch)
                errors.append({"anchor_sid": anchor_sid, "error": repr(exc)})
                continue
            if result.get("folded"):
                folded.append(result)
            elif "error" in result:
                errors.append(result)
        return {"candidates": len(candidates), "folded": folded, "errors": errors}

    async def verify_round_trip_sample(
        self, *, n: int = 20, harness: str = _HARNESS,
    ) -> RoundTripReport:
        """THE ROUND-TRIP PROOF, following the same principle osiris_preflight.py's own
        plain-dump `drill()` holds, extended to the soul store: a backup that's never
        been restored is a hope, not a backup.
        Picks up to `n` RANDOM sessions still ingested, reconstructs each from
        soul_lines alone via `rematerialize_to_disk` (reusing `_stream_verified_write`'s
        own proven streaming writer and its sha256, no second hashing implementation),
        and compares that hash against the SAME file's own hash, streamed too, never
        loaded whole (`_hash_file_streamed`, `asyncio.to_thread` off the event loop,
        the same 307MB-question discipline this whole module already holds).

        A SAMPLE, not a full sweep: thousands of sessions makes verifying every one on
        every weekly preflight tick expensive for no proportional gain. A mismatch
        anywhere in the hash chain is exactly as loud from a sample as from the whole
        population, and the chain itself (`verify_chain`) already re-derives every
        line's own hash from its neighbors, so a corruption two sessions away from the
        sample was never going to be silent regardless.

        A session whose on-disk file no longer exists (pruned, moved, archived into
        long-term transcript tarballs) is SKIPPED, never a failure of this
        check; that absence is a separate retention concern (cache with a budget), not
        proof the store's own content is wrong.

        LIVE SESSIONS ARE SKIPPED TOO, COUNTED SEPARATELY FROM A PASS: a full sweep run
        found 2 of 5 raw mismatches were sessions still being actively appended to at
        sweep time (the file's own mtime was newer than last_ingested_at), the SAME
        guard `rematerialize_to_disk` already uses to refuse overwriting a live
        transcript, applied here to avoid comparing a frozen store snapshot against a
        moving target. `RoundTripReport.skipped_live` names the count explicitly: a
        caller must report it as "skipped live: N", never fold it silently into a
        clean pass.

        SAMPLES BOTH TIERS: up to half the sample
        comes from `soul_lines_cold` (a folded session), the rest from `soul_lines`
        directly (hot); `rematerialize_to_disk` already reads through whichever tier
        answers, so this proves the cold tier's own reconstruction is byte-identical to
        the file on disk, not just that it exists. Gracefully all-hot before any
        session has ever been folded (a fresh install, or one younger than `idle_days`);
        a cold pool of zero is not a failure, just nothing to draw from yet."""
        import tempfile

        half = max(1, n // 2)
        cold_rows = await self.pool.fetch(
            "SELECT s.anchor_sid, s.source_path, s.last_ingested_at FROM soul_sessions s "
            "JOIN soul_lines_cold c ON c.harness=s.harness AND c.anchor_sid=s.anchor_sid "
            "WHERE s.harness=$1 ORDER BY random() LIMIT $2", harness, half)
        hot_rows = await self.pool.fetch(
            "SELECT s.anchor_sid, s.source_path, s.last_ingested_at FROM soul_sessions s "
            "WHERE s.harness=$1 AND NOT EXISTS ("
            "  SELECT 1 FROM soul_lines_cold c "
            "  WHERE c.harness=s.harness AND c.anchor_sid=s.anchor_sid) "
            "ORDER BY random() LIMIT $2", harness, n - len(cold_rows))
        rows = list(cold_rows) + list(hot_rows)
        failures: list[dict[str, str]] = []
        skipped_live = 0
        cwd_rewrites = 0
        legacy_count = 0
        for row in rows:
            anchor_sid, source_path = row["anchor_sid"], row["source_path"]
            src = Path(source_path)
            mtime = _path_mtime(src)
            if mtime is None:
                continue  # gone since ingest, a separate retention concern, not this check's
            if mtime > row["last_ingested_at"]:
                skipped_live += 1  # still being appended to, a moving target, not a defect
                continue
            # LEGACY-PLAINTEXT COUNT: a cheap peek at whichever tier
            # holds this session. This round-trip check is fallback-tolerant (a legacy
            # row verifies byte-identical same as an encrypted one), so this count is
            # the ONLY place this receipt surfaces that the migration still has work
            # left on the sessions it happened to sample.
            cold_peek = await self._cold_row(harness, anchor_sid)
            if cold_peek is not None:
                if not is_encrypted(bytes(cold_peek["content_gzip"])):
                    legacy_count += 1
            else:
                first = await self.pool.fetchval(
                    "SELECT raw_line FROM soul_lines WHERE harness=$1 AND anchor_sid=$2 "
                    "ORDER BY line_idx ASC LIMIT 1", harness, anchor_sid)
                if first is not None and not is_encrypted(bytes(first)):
                    legacy_count += 1
            with tempfile.TemporaryDirectory() as tmpdir:
                scratch = Path(tmpdir) / f"{anchor_sid}.roundtrip"
                result = await self.rematerialize_to_disk(
                    anchor_sid, dest=str(scratch), force=True, harness=harness)
                if "error" in result:
                    failures.append({"anchor_sid": anchor_sid, "error": result["error"]})
                    continue
                src_hash = await asyncio.to_thread(_hash_file_streamed, src)
                if src_hash != result["sha256"]:
                    if await asyncio.to_thread(_differs_only_by_cwd, scratch, src):
                        cwd_rewrites += 1
                        continue
                    failures.append({
                        "anchor_sid": anchor_sid,
                        "error": f"byte mismatch: soul_lines reconstructs to "
                                 f"{result['sha256'][:12]}…, the file on disk hashes to "
                                 f"{src_hash[:12]}…",
                    })
        return RoundTripReport(
            failures=failures, skipped_live=skipped_live, cwd_rewrites=cwd_rewrites,
            legacy_count=legacy_count)

    async def verify_crush_round_trip_sample(self, *, n: int = 20) -> RoundTripReport:
        """THE ROUND-TRIP PROOF, CRUSH'S OWN VERSION: `verify_round_
        trip_sample` above compares a rematerialized FILE against the disk copy it came
        from, meaningless for crush, where there is no per-session file, only rows in
        a crush.db shared by many sessions. Here the comparison is LIVE: re-read the
        session's messages from its own crush.db right now, re-canonicalize each with
        the SAME `_crush_line_bytes` ingest used, and compare against what soul_lines
        (or the cold tier) actually stored, proving the store still agrees with the
        source, not just that it once did.

        `anchor_sid` only ever carries an 8-char PREFIX of crush's own session id
        (`CrushSqliteAdapter.discover`'s own truncation), never stored durably as the
        full id anywhere, so the full id is re-resolved the SAME way `discover` itself
        does (`id LIKE prefix || '%'`), never guessed or reconstructed a second way.

        A session whose db no longer exists, or whose id no longer resolves (deleted,
        vacuumed since ingest), is SKIPPED, the same law `verify_round_trip_sample`
        already holds: absence is a separate retention concern, never proof the store is
        wrong. `skipped_live` stays 0 here: crush has no observed mtime-vs-ingest
        staleness signal the way a JSONL file does; a message row is either there or
        it isn't."""
        import sqlite3

        rows = await self.pool.fetch(
            "SELECT anchor_sid, source_path FROM soul_sessions WHERE harness=$1 "
            "ORDER BY random() LIMIT $2", _CRUSH_HARNESS, n)
        failures: list[dict[str, str]] = []
        for row in rows:
            anchor_sid, db_path = row["anchor_sid"], row["source_path"]
            if not _path_is_file(Path(db_path)):
                continue
            stored = await self._all_raw_lines(_CRUSH_HARNESS, anchor_sid)
            if stored is None:
                continue

            def _read_live(db_path: str = db_path, anchor_sid: str = anchor_sid,
                            ) -> list[tuple[Any, ...]] | None:
                try:
                    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
                except sqlite3.Error:
                    return None
                try:
                    full_id = conn.execute(
                        "SELECT id FROM sessions WHERE id LIKE ? || '%' LIMIT 1",
                        (anchor_sid,)).fetchone()
                    if full_id is None:
                        return None
                    cols = ", ".join(_CRUSH_ROW_COLUMNS)
                    return conn.execute(
                        f"SELECT {cols} FROM messages WHERE session_id = ? "
                        "ORDER BY rowid ASC", (full_id[0],)).fetchall()
                except sqlite3.Error:
                    return None
                finally:
                    conn.close()

            live_rows = await asyncio.to_thread(_read_live)
            if live_rows is None:
                continue
            live_lines = [_crush_line_bytes(_crush_row_dict(r)) for r in live_rows]
            if live_lines != stored:
                failures.append({
                    "anchor_sid": anchor_sid,
                    "error": f"crush live mismatch: {len(stored)} line(s) stored, "
                             f"{len(live_lines)} live, content diverges",
                })
        return RoundTripReport(failures=failures, skipped_live=0)

    async def verify_dsh_round_trip_sample(self, *, n: int = 20) -> RoundTripReport:
        """THE ROUND-TRIP PROOF, DSH'S OWN VERSION: unlike `verify_round_trip_sample`
        above, a plain byte comparison against `source_path` on disk would NEVER
        match: the store holds the DECOMPRESSED lines `ingest_dsh_session` chained,
        while `source_path` names the zstd-COMPRESSED file. Same live-re-read shape
        `verify_crush_round_trip_sample` already uses instead: re-decompress the
        session's own file right now (the SAME `_decompress_bytes` + `_split_lines`
        pair `ingest_dsh_session` itself uses, so this proves the store agrees with
        what a real ingest would produce today, not a second, drifting comparison),
        and compare against what soul_lines (or the cold tier) actually stored.

        A session whose zstd file no longer exists, or no longer decompresses, is
        SKIPPED, the same law `verify_round_trip_sample`/`verify_crush_round_trip_
        sample` both already hold: absence is a separate retention concern, never proof
        the store is wrong. `skipped_live` stays 0: the harness rewrites the whole file
        fresh on every save, so there is no meaningful mtime-vs-last-ingest staleness
        signal the way a growing claude-code JSONL file has; the live re-decompress
        IS the freshness check."""
        from src.ingest.harness.dsh import _decompress_bytes

        rows = await self.pool.fetch(
            "SELECT anchor_sid, source_path FROM soul_sessions WHERE harness=$1 "
            "ORDER BY random() LIMIT $2", _DSH_HARNESS, n)
        failures: list[dict[str, str]] = []
        for row in rows:
            anchor_sid, source_path = row["anchor_sid"], row["source_path"]
            src = Path(source_path)
            if not _path_is_file(src):
                continue
            stored = await self._all_raw_lines(_DSH_HARNESS, anchor_sid)
            if stored is None:
                continue
            content = await asyncio.to_thread(_decompress_bytes, src)
            if content is None:
                continue
            live_lines = await asyncio.to_thread(_split_lines, content)
            if live_lines != stored:
                failures.append({
                    "anchor_sid": anchor_sid,
                    "error": f"dsh live mismatch: {len(stored)} line(s) stored, "
                             f"{len(live_lines)} live, content diverges",
                })
        return RoundTripReport(failures=failures, skipped_live=0)


async def encrypt_existing_soul_lines(
    pool: asyncpg.Pool, *, batch_size: int = 2000, dry_run: bool = True,
    fernet: MultiFernet | None = None, on_batch: Any = None,
) -> dict[str, Any]:
    """THE MIGRATION: encrypts every EXISTING soul_lines/soul_lines_
    cold row written before this build landed. Every write from now on already
    encrypts itself (`_encrypt_rows`/`fold_to_cold_tier`); this is the one-time backward
    pass over what's already in the table (measured live: 1,255,671
    soul_lines rows, 0 soul_lines_cold rows; a fresh install may find nothing to do).

    IDEMPOTENT AND SAFE TO RE-RUN, including mid-deploy against a daemon still
    ingesting: each row is DECRYPTED FIRST under the CURRENT primary key
    (`get_soul_fernet`); success means it is already migrated (skipped, counted, never
    re-written); `InvalidToken` means it is still legacy plaintext, encrypted in place.
    A row a live `ingest_path` call writes DURING this migration's own run is already
    ciphertext by the time this function ever sees it (the write path landed first),
    so it is correctly skipped, never double-encrypted.

    KEYSET-PAGINATED, never `OFFSET` (the same 307MB-question discipline this module
    holds elsewhere, generalized): `(harness, anchor_sid, line_idx)`, `soul_lines`' own
    primary key, orders every page, so a row appended by a concurrent live ingest lands
    AFTER this migration's own moving cursor and is picked up by this same run if it
    arrives in time, or by the next idempotent re-run if it doesn't; an OFFSET-based
    page would silently skip or duplicate rows under exactly that concurrent-write
    condition.

    `fernet=` (`osiris soul-key status --path`) overrides the CURRENT
    process's own `get_soul_fernet()` lookup: `cmd_soul_key`'s status
    action needs to census against an explicit, non-default key path rather than
    whatever `OSIRIS_SOUL_KEY_FILE`/the installed unit resolves to; every other
    caller leaves it None and gets the ordinary live-primary behavior, unchanged.

    `dry_run=True` (the default) counts what WOULD migrate without writing.

    `on_batch=` (the --apply readiness pass): fired after EVERY hot-tier page with live
    progress, `(migrated_so_far, already_so_far, batch_number)`, for a caller running
    this against a box that measured 1,255,671 rows once already (this function's own
    docstring, above): a silent multi-minute `--apply` with nothing on stdout reads as a
    hang, not progress. None (the default) is a no-op: every existing caller keeps its
    own current silence."""
    import time

    started_at = time.monotonic()
    fernet = fernet or get_soul_fernet()
    hot_migrated = 0
    hot_already = 0
    hot_batches = 0
    cursor: tuple[str, str, int] | None = None
    while True:
        if cursor is None:
            rows = await pool.fetch(
                "SELECT harness, anchor_sid, line_idx, raw_line FROM soul_lines "
                "ORDER BY harness, anchor_sid, line_idx LIMIT $1", batch_size)
        else:
            h, a, idx = cursor
            rows = await pool.fetch(
                "SELECT harness, anchor_sid, line_idx, raw_line FROM soul_lines "
                "WHERE (harness, anchor_sid, line_idx) > ($1, $2, $3) "
                "ORDER BY harness, anchor_sid, line_idx LIMIT $4", h, a, idx, batch_size)
        if not rows:
            break
        updates: list[tuple[bytes, str, str, int]] = []
        for row in rows:
            raw = bytes(row["raw_line"])
            try:
                fernet.decrypt(raw)
                hot_already += 1
            except InvalidToken:
                updates.append(
                    (fernet.encrypt(raw), row["harness"], row["anchor_sid"], row["line_idx"]))
        if updates and not dry_run:
            async with pool.acquire() as conn:
                await conn.executemany(
                    "UPDATE soul_lines SET raw_line=$1 "
                    "WHERE harness=$2 AND anchor_sid=$3 AND line_idx=$4", updates)
        hot_migrated += len(updates)
        hot_batches += 1
        if on_batch is not None:
            on_batch(hot_migrated, hot_already, hot_batches)
        last = rows[-1]
        cursor = (last["harness"], last["anchor_sid"], last["line_idx"])
        if len(rows) < batch_size:
            break
    cold_migrated = 0
    cold_already = 0
    for row in await pool.fetch("SELECT harness, anchor_sid, content_gzip FROM soul_lines_cold"):
        blob = bytes(row["content_gzip"])
        try:
            fernet.decrypt(blob)
            cold_already += 1
        except InvalidToken:
            cold_migrated += 1
            if not dry_run:
                await pool.execute(
                    "UPDATE soul_lines_cold SET content_gzip=$1 "
                    "WHERE harness=$2 AND anchor_sid=$3",
                    fernet.encrypt(blob), row["harness"], row["anchor_sid"])
    return {"dry_run": dry_run, "hot_migrated": hot_migrated, "hot_already_encrypted": hot_already,
           "cold_migrated": cold_migrated, "cold_already_encrypted": cold_already,
           "hot_batches": hot_batches, "elapsed_secs": round(time.monotonic() - started_at, 3)}


async def rewrap_soul_lines_key(
    pool: asyncpg.Pool, *, new_fernet: Fernet, old_fernet: Fernet,
    batch_size: int = 2000, dry_run: bool = True,
) -> dict[str, Any]:
    """The key rotation's own re-wrap pass (`osiris soul-key rotate`):
    a GENUINELY DIFFERENT operation from `encrypt_existing_soul_lines` above, which
    this deliberately does not touch or extend. That function's own decrypt-or-encrypt
    branch treats "decrypts under ANY key already" as done, correct for the
    plaintext-to-encrypted migration it exists for, but WRONG here: a row still
    encrypted under the OLD (about-to-be-retired) key decrypts FINE under a
    `MultiFernet([old, ...])`, yet still needs re-writing onto the NEW primary before
    the old key can ever be safely deleted. This function's own decrypt fallback
    sequence is exactly that distinction: `new_fernet.decrypt` alone (single-key, never
    Multi); success means already on the new primary, skip; failure falls to
    `old_fernet.decrypt`; success means it's a legacy-key row, re-encrypt under
    `new_fernet` and write back; failure under BOTH is a genuine break (plaintext that
    predates encryption entirely, or corruption, or the wrong old key given) and is
    counted, NEVER silently skipped or crashed on. `soul_key_rotate --finish` refuses
    to run while `broken` is nonzero, the same "never a silent gap" law
    `encrypt_existing_soul_lines` already holds for `dry_run`.

    KEYSET-PAGINATED, never OFFSET: identical shape and identical reasoning to
    `encrypt_existing_soul_lines`'s own docstring (a concurrent live write lands
    after this migration's own moving cursor, picked up by this run if it arrives in
    time or the next idempotent re-run if it doesn't).

    IDEMPOTENT AND SAFE TO RE-RUN: a row already on `new_fernet` is always the first
    branch checked and always skipped. Running this twice after the daemons have
    restarted (picking up the new primary and writing fresh rows under it already)
    costs nothing beyond the scan itself.

    `dry_run=True` (the default) counts what WOULD re-wrap without writing: the
    exact receipt `osiris soul-key rotate --finish` checks is clean before it ever
    calls `soul_crypto.soul_key_rotate_finish`.

    BROKEN ROWS ARE COUNTED, NEVER ACCUMULATED WITHOUT BOUND: a genuinely wrong
    `old_fernet` (a stale/corrupted `.legacy` file, or someone hand-editing it)
    would make EVERY row in the table "broken". A live population runs into the
    millions, and a plain unbounded list of per-row dicts at that scale is exactly
    the kind of unforced memory cost this codebase's own standing lesson on sampling
    warns about. `*_broken_count` is the real, exact total; `*_broken_sample` caps
    at `_REWRAP_BROKEN_SAMPLE_CAP` entries, enough for a human to recognize the
    failure shape (one session's rows? every row?) without holding the whole
    population in memory for a receipt nobody reads row-by-row."""
    hot_rewrapped = 0
    hot_already = 0
    hot_broken_count = 0
    hot_broken_sample: list[dict[str, Any]] = []
    cursor: tuple[str, str, int] | None = None
    while True:
        if cursor is None:
            rows = await pool.fetch(
                "SELECT harness, anchor_sid, line_idx, raw_line FROM soul_lines "
                "ORDER BY harness, anchor_sid, line_idx LIMIT $1", batch_size)
        else:
            h, a, idx = cursor
            rows = await pool.fetch(
                "SELECT harness, anchor_sid, line_idx, raw_line FROM soul_lines "
                "WHERE (harness, anchor_sid, line_idx) > ($1, $2, $3) "
                "ORDER BY harness, anchor_sid, line_idx LIMIT $4", h, a, idx, batch_size)
        if not rows:
            break
        updates: list[tuple[bytes, str, str, int]] = []
        for row in rows:
            raw = bytes(row["raw_line"])
            try:
                new_fernet.decrypt(raw)
                hot_already += 1
                continue
            except InvalidToken:
                pass
            try:
                plaintext = old_fernet.decrypt(raw)
            except InvalidToken:
                hot_broken_count += 1
                if len(hot_broken_sample) < _REWRAP_BROKEN_SAMPLE_CAP:
                    hot_broken_sample.append({
                        "harness": row["harness"], "anchor_sid": row["anchor_sid"],
                        "line_idx": row["line_idx"],
                    })
                continue
            updates.append(
                (new_fernet.encrypt(plaintext), row["harness"], row["anchor_sid"],
                 row["line_idx"]))
        if updates and not dry_run:
            async with pool.acquire() as conn:
                await conn.executemany(
                    "UPDATE soul_lines SET raw_line=$1 "
                    "WHERE harness=$2 AND anchor_sid=$3 AND line_idx=$4", updates)
        hot_rewrapped += len(updates)
        last = rows[-1]
        cursor = (last["harness"], last["anchor_sid"], last["line_idx"])
        if len(rows) < batch_size:
            break
    cold_rewrapped = 0
    cold_already = 0
    cold_broken_count = 0
    cold_broken_sample: list[dict[str, Any]] = []
    for row in await pool.fetch("SELECT harness, anchor_sid, content_gzip FROM soul_lines_cold"):
        blob = bytes(row["content_gzip"])
        try:
            new_fernet.decrypt(blob)
            cold_already += 1
            continue
        except InvalidToken:
            pass
        try:
            plaintext = old_fernet.decrypt(blob)
        except InvalidToken:
            cold_broken_count += 1
            if len(cold_broken_sample) < _REWRAP_BROKEN_SAMPLE_CAP:
                cold_broken_sample.append(
                    {"harness": row["harness"], "anchor_sid": row["anchor_sid"]})
            continue
        cold_rewrapped += 1
        if not dry_run:
            await pool.execute(
                "UPDATE soul_lines_cold SET content_gzip=$1 "
                "WHERE harness=$2 AND anchor_sid=$3",
                new_fernet.encrypt(plaintext), row["harness"], row["anchor_sid"])
    # THE TRAINED COMPRESSION DICTIONARIES (soul_dicts) are sealed with the soul key like the
    # lines, so a rotation re-seals them too; counted separately, and folded into the
    # clean-to-finish gate below so a dictionary left on the old key blocks `--finish`.
    dict_rewrapped = 0
    dict_already = 0
    dict_broken_count = 0
    for row in await pool.fetch("SELECT id, sealed_dict FROM soul_dicts"):
        blob = bytes(row["sealed_dict"])
        try:
            new_fernet.decrypt(blob)
            dict_already += 1
            continue
        except InvalidToken:
            pass
        try:
            plaintext = old_fernet.decrypt(blob)
        except InvalidToken:
            dict_broken_count += 1
            continue
        dict_rewrapped += 1
        if not dry_run:
            await pool.execute(
                "UPDATE soul_dicts SET sealed_dict=$1 WHERE id=$2",
                new_fernet.encrypt(plaintext), row["id"])
    # "clean to finish" (osiris soul-key rotate --finish's own gate) means a FRESH
    # dry_run=True call finds nothing left on the old key and nothing broken.
    # `cmd_soul_key` computes that directly off this receipt's own counts rather
    # than this function guessing at the caller's own dry_run intent.
    return {
        "dry_run": dry_run,
        "hot_rewrapped": hot_rewrapped, "hot_already_on_new_key": hot_already,
        "hot_broken_count": hot_broken_count, "hot_broken_sample": hot_broken_sample,
        "cold_rewrapped": cold_rewrapped, "cold_already_on_new_key": cold_already,
        "cold_broken_count": cold_broken_count, "cold_broken_sample": cold_broken_sample,
        "dict_rewrapped": dict_rewrapped, "dict_already_on_new_key": dict_already,
        "dict_broken_count": dict_broken_count,
    }


def _hash_file_streamed(path: Path, chunk_size: int = 1 << 20) -> str:
    """sha256 of `path`, read in bounded chunks: never the whole file in memory at
    once, the same discipline `_stream_verified_write`'s own reconstruction already
    holds on the soul_lines side of this comparison."""
    hasher = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()


def _differs_only_by_cwd(stored: Path, disk: Path) -> bool:
    """THE NAMED-CLASS CHECK: does `disk`
    differ from `stored` in EXACTLY the shape `mounts._rewrite_transcript_cwd` produces,
    every line either byte-identical, or a JSON object whose ONLY differing top-level
    key is `cwd`? That function's own re-serialization (`json.dumps(obj, ensure_ascii=
    False, separators=(",", ":"))`) is reproduced here bit-for-bit so a line it touched
    always re-normalizes to the SAME bytes `stored` already has, never a near-miss from
    a different key order or spacing convention.

    Read line-by-line, bounded memory (never the whole file), same discipline every
    other comparison in this module holds. A LINE COUNT MISMATCH, or any line that
    differs in something OTHER than `cwd` (a real edit, truncation, tamper), returns
    False immediately: this check only ever explains away the one known, sanctioned
    edit shape; anything else falls straight through to the caller's own real-failure
    path, exactly as before this class existed."""
    with stored.open("rb") as sf, disk.open("rb") as df:
        for stored_line, disk_line in zip(sf, df, strict=False):
            if stored_line == disk_line:
                continue
            try:
                s_obj = json.loads(stored_line)
                d_obj = json.loads(disk_line)
            except ValueError:
                return False
            if not (isinstance(s_obj, dict) and isinstance(d_obj, dict)):
                return False
            if s_obj.get("cwd") == d_obj.get("cwd"):
                return False  # differs, but NOT in cwd, a real change, not this class
            d_obj["cwd"] = s_obj.get("cwd")
            if d_obj != s_obj:
                return False  # something else changed too, not a pure cwd rewrite
        # strict=False silently stops at the shorter iterator: a genuine line-count
        # mismatch (truncation, a real append) must not read as "identical so far"
        remaining_stored = sf.readline()
        remaining_disk = df.readline()
        if remaining_stored or remaining_disk:
            return False
    return True
