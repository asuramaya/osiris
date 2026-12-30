"""Telling the operator that a way into the soul key was added or removed.

Every time a recovery code or a security key is added to the envelope or removed from it, by the
terminal or by the console, the operator's desk (For you) gets one line in plain words: what, its
label, when, by which way, and what to do if it was not them. The line can never be lost:

- BEFORE the change the notice is written down on this computer, as pending (`promise`). When the
  change is made it becomes owed in full words (`confirm`); when no change was made it is dropped
  (`cancel`). A notice owed stays in a private file next to the drill's record until it has reached
  the desk, so a database that is away only delays it: the next command, the console and the daily
  check (`deliver`) send what is owed.
- A way in can also be changed past our commands (the file edited by hand, a copy restored). The
  regular check compares the recipients now in the file with the ones last seen (`find_changes`) and
  tells every difference as owed, in the same words, saying that no command of ours did it.
  The first look has nothing to compare with: it only remembers who is there.

A notice names a way in by its label and its id. It never holds a code, a key or anything that
opens the envelope."""
from __future__ import annotations

import asyncio
import logging
import secrets
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from src.ingest import soul_envelope
from src.orchestrator.envelope_drill import _locked_record, _write_record, read_record

log = logging.getLogger(__name__)

_OWED = "_owed"
_SEEN = "_seen"
PENDING_SECS = 600            # a promise this old with no change behind it is dropped

ADDED = "added"
REMOVED = "removed"

WAY_TERMINAL = "from the terminal"
WAY_CONSOLE = "from the console"
WAY_PAST = ("outside our commands: the recovery file changed and no command of ours made the "
            "change")

_KIND_WORDS = {soul_envelope.KIND_HARDWARE: "a security key",
               soul_envelope.KIND_CODE: "a recovery code"}


def _now() -> datetime:
    return datetime.now(UTC)


def _stamp(when: datetime) -> str:
    return when.strftime("%Y-%m-%d %H:%M UTC")


def words(action: str, *, kind: str | None, label: str, rid: str, way: str, when: datetime) -> str:
    """The line the operator reads. Plain words; no code and no key in it."""
    what = _KIND_WORDS.get(str(kind), "a way in")
    name = f"{what} named \"{label}\" ({rid})" if label else f"{what} ({rid})"
    if action == ADDED:
        return (f"A way into the soul key was added: {name}, at {_stamp(when)}, {way}. "
                f"If this was not you: remove it now (osiris soul-key envelope remove "
                f"--recipient {rid}) and change the master key (osiris soul-key rotate), "
                "because a copy that was taken stays good after the way in is removed.")
    return (f"A way into the soul key was removed: {name}, at {_stamp(when)}, {way}. "
            "If this was not you: check who can reach your account, add a way in again if you "
            "lost one, and change the master key (osiris soul-key rotate).")


def _edit(change: Any) -> None:
    """Read, change and write the drill's record under its lock."""
    with _locked_record():
        record = read_record()
        change(record)
        _write_record(record)


def _recipients() -> dict[str, dict[str, Any]] | None:
    """Who is in the file now: id to {kind, label, added_at}; None when the file cannot be read
    (the regular check says so itself: an unreadable file is not an empty envelope)."""
    try:
        listed = soul_envelope.envelope_recipients()
    except soul_envelope.EnvelopeUnreadable:
        return None
    return {r["id"]: {"kind": r.get("kind"), "label": r.get("label") or "",
                      "added_at": r.get("added_at")} for r in listed if r.get("id")}


def promise(action: str, *, label: str, kind: str | None, way: str, rid: str | None = None) -> str:
    """Write the notice down BEFORE the change; returns its number. Pending until `confirm`."""
    note = secrets.token_hex(4)

    def put(record: dict[str, Any]) -> None:
        owed = dict(record.get(_OWED) or {})
        owed[note] = {"state": "pending", "action": action, "label": label, "kind": kind,
                      "way": way, "rid": rid, "at": _now().isoformat(), "body": None}
        record[_OWED] = owed
    _edit(put)
    return note


def cancel(note: str) -> None:
    """No change was made: the promise is dropped."""
    def drop(record: dict[str, Any]) -> None:
        owed = dict(record.get(_OWED) or {})
        owed.pop(note, None)
        record[_OWED] = owed
    _edit(drop)


def _compare(record: dict[str, Any], now_in: dict[str, dict[str, Any]], when: datetime,
             *, own: str | None = None) -> int:
    """Make every difference between who was last seen and who is in the file an owed notice (the
    way: outside our commands), and bring the list of who was seen up to date. `own` is a way in
    that a command of ours has just added or removed: it is not told as a change past our
    commands. The first look (nothing seen yet) only remembers. Returns how many were made owed."""
    seen = (record.get(_SEEN) or {}).get("recipients")
    made = 0
    if isinstance(seen, dict):
        owed_now = dict(record.get(_OWED) or {})
        for rid, info in now_in.items():
            if rid not in seen and rid != own:
                owed_now[secrets.token_hex(4)] = _owed_entry(ADDED, rid, info, when)
                made += 1
        for rid, info in seen.items():
            if rid not in now_in and rid != own:
                owed_now[secrets.token_hex(4)] = _owed_entry(REMOVED, rid, info, when)
                made += 1
        record[_OWED] = owed_now
    record[_SEEN] = {"recipients": now_in, "at": when.isoformat()}
    return made


def confirm(note: str, *, recipient: dict[str, Any]) -> None:
    """The change was made: the notice is now owed in full words. Whatever else differs between
    the file and who was last seen (a way in added or removed past our commands, not told yet) is
    made owed at this moment, before our own change is remembered, so a command of ours never
    swallows what the check has not looked at yet."""
    when = _now()
    now_in = _recipients()

    def settle(record: dict[str, Any]) -> None:
        owed = dict(record.get(_OWED) or {})
        entry = dict(owed.get(note) or {})
        if not entry:
            return
        rid = str(recipient.get("id") or entry.get("rid") or "")
        entry.update(state="owed", rid=rid, at=when.isoformat(), body=words(
            str(entry["action"]), kind=recipient.get("kind") or entry.get("kind"),
            label=str(recipient.get("label") or entry.get("label") or ""), rid=rid,
            way=str(entry["way"]), when=when))
        owed[note] = entry
        record[_OWED] = owed
        if now_in is not None:
            _compare(record, now_in, when, own=rid)
    _edit(settle)


def owed() -> dict[str, dict[str, Any]]:
    got = read_record().get(_OWED) or {}
    return {k: v for k, v in got.items() if isinstance(v, dict)}


def _claim(now: datetime) -> list[tuple[str, dict[str, Any]]]:
    """Take the notices to send: each flips from owed to sending under the lock, so two commands
    running together do not both send it. One left sending for longer than PENDING_SECS (a crash
    after sending, before it was dropped) is taken again: a notice may come twice, never not at
    all. Pending promises with no change behind them for that long are dropped."""
    taken: list[tuple[str, dict[str, Any]]] = []

    def take(record: dict[str, Any]) -> None:
        current = dict(record.get(_OWED) or {})
        for note, entry in sorted(current.items(), key=lambda kv: str(kv[1].get("at"))):
            if not isinstance(entry, dict):
                continue
            state, at = entry.get("state"), _parse(entry.get("claimed_at") or entry.get("at"))
            old = at is not None and (now - at).total_seconds() > PENDING_SECS
            if state == "pending" and old:
                current.pop(note, None)
            elif entry.get("body") and (state == "owed" or (state == "sending" and old)):
                entry = {**entry, "state": "sending", "claimed_at": now.isoformat()}
                current[note] = entry
                taken.append((note, entry))
        record[_OWED] = current
    _edit(take)
    return taken


def _release(note: str) -> None:
    """A notice that could not be sent goes back to owed."""
    def back(record: dict[str, Any]) -> None:
        current = dict(record.get(_OWED) or {})
        if note in current:
            current[note] = {**current[note], "state": "owed"}
            record[_OWED] = current
    _edit(back)


async def deliver(pool: Any) -> list[str]:
    """Send every owed notice to the operator's desk and drop each one that went. A notice that
    could not be sent stays owed: it is tried again by the next command, the console or the daily
    check."""
    from src.orchestrator.mailbox import send_message

    told: list[str] = []
    for note, entry in _claim(_now()):
        try:
            await send_message(
                pool, from_agent="cron:envelope_notice", from_project="osiris",
                to_project="operator", body=str(entry["body"]), desk_kind="hands",
                dedup_window_secs=3600)
        except Exception:  # noqa: BLE001 - it stays owed; nothing here may lose it or fail a command
            log.warning("a notice about the envelope could not be sent yet", exc_info=True)
            _release(note)
            continue
        cancel(note)
        told.append(str(entry["body"]))
    return told


def _parse(value: object) -> datetime | None:
    try:
        when = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def find_changes() -> int:
    """Compare who is in the file now with who was last seen, and make every difference an owed
    notice (the way: outside our commands). The first look only remembers. Returns how many were
    made owed. Nothing here sends anything: `deliver` does."""
    now_in = _recipients()
    if now_in is None:
        return 0
    made = 0
    when = _now()

    def compare(record: dict[str, Any]) -> None:
        nonlocal made
        made = _compare(record, now_in, when)
    _edit(compare)
    return made


def _owed_entry(action: str, rid: str, info: dict[str, Any], when: datetime) -> dict[str, Any]:
    return {"state": "owed", "action": action, "rid": rid, "label": info.get("label") or "",
            "kind": info.get("kind"), "way": WAY_PAST, "at": when.isoformat(),
            "body": words(action, kind=info.get("kind"), label=str(info.get("label") or ""),
                          rid=rid, way=WAY_PAST, when=when)}


NOT_WRITTEN = ("the change was made, but the notice to your desk could not be written down. Tell "
               "your desk yourself, and check the envelope with `osiris soul-key envelope list`: "
               "the daily check will also tell a change it finds there")
NOT_PROMISED = ("nothing was changed: the notice to you could not be written down first, and a "
                "way in is never changed without one")


async def with_notice(
    action: str, *, label: str, kind: str | None, way: str, change: Callable[[], dict[str, Any]],
    pool: Any = None, rid: str | None = None,
    recipient_of: Callable[[dict[str, Any]], dict[str, Any] | None] | None = None,
) -> dict[str, Any]:
    """Make one change to who the key is sealed to, with its notice. The notice is written down
    BEFORE `change` runs (if that cannot be done, nothing is changed); a refused change drops it;
    a made change makes it owed and, when `pool` is given, sends it at once. The result says
    whether the notice reached the desk (`notice`: "sent") or is owed until the database is back
    ("owed"). `change` is the call into soul_envelope, run off the loop. `recipient_of` says who was
    made when the change does not name them itself (the first enrollment)."""
    try:
        note = await asyncio.to_thread(promise, action, label=label, kind=kind, way=way, rid=rid)
    except Exception:  # noqa: BLE001 - no notice, no change
        log.warning("a notice about the envelope could not be written down", exc_info=True)
        return {"error": NOT_PROMISED}
    try:
        out = await asyncio.to_thread(change)
    except BaseException:
        await asyncio.to_thread(cancel, note)
        raise
    made = (recipient_of(out) if recipient_of is not None and "error" not in out
            else out.get("recipient") or out.get("removed"))
    if "error" in out or not isinstance(made, dict):
        await asyncio.to_thread(cancel, note)
        return out
    try:
        await asyncio.to_thread(confirm, note, recipient=made)
    except Exception:  # noqa: BLE001 - the change was made: its result (a new code) must come back
        log.warning("a notice about the envelope could not be written down after the change",
                    exc_info=True)
        out["notice"] = "lost"
        out["notice_note"] = NOT_WRITTEN
        return out
    out["notice"] = "owed"
    if pool is not None:
        try:
            if await deliver(pool):
                out["notice"] = "sent"
        except Exception:  # noqa: BLE001 - it stays owed
            log.warning("a notice about the envelope could not be sent yet", exc_info=True)
    return out
