"""THE READ TRIANGLE: server-rendered plain text for read verbs, so a slash command
prints one string verbatim instead of the model receiving JSON and re-prettifying it at
token cost (that cost tokens: the JSON was dumped into the model, and the model then
tried to prettify it).

INITIAL SCOPE: only `get_status`'s render='text' shipped in the first pass, a single
generic line-per-field renderer, deliberately NOT a hand-tuned layout per verb (that is
real design work per verb: backlog's bands, threads' one-liners, roster's occupancy
glyphs, mail's fyi-folding, team's live/owe/envelope split). Reusing this same generic
renderer for those verbs without designing their own compact shape would just move the
JSON-dump problem one layer down. Scoped deliberately, not an oversight; the remaining
verbs plus slash faces and console faces followed as a separate pass.
"""
from __future__ import annotations

import json
from typing import Any

_STATUS_FIELD_ORDER = ("you", "project", "model", "seat", "mail")


def render_status_text(result: dict[str, Any]) -> str:
    """One line per field, ordered fields first, then whatever else is present (e.g.
    `fleet_pulse`, a vacant-seats note): never drops a key silently, the same rule
    cli_render.py holds itself to. Nested values render as compact (no-space) JSON on
    their own line rather than being expanded, since this is a glance, not a dump."""
    lines: list[str] = []
    seen: set[str] = set()
    for key in _STATUS_FIELD_ORDER:
        if key in result:
            lines.append(_render_line(key, result[key]))
            seen.add(key)
    for key, value in result.items():
        if key in seen:
            continue
        lines.append(_render_line(key, value))
    return "\n".join(lines)


def _render_line(key: str, value: Any) -> str:
    if isinstance(value, (dict, list)):
        return f"{key}: {json.dumps(value, separators=(',', ':'))}"
    return f"{key}: {value}"


BACKLOG_BAND_CAP = 20


def render_backlog_text(rows: list[dict[str, Any]]) -> str:
    """One line per project, already ordered by the caller (backlog()'s own sort: the
    caller's own project first, then past-window projects, then by open count): this
    function only CAPS and FORMATS, never reorders. Caps at `BACKLOG_BAND_CAP`, the
    remainder folded into one trailing count line rather than silently dropped."""
    shown, remainder = rows[:BACKLOG_BAND_CAP], max(0, len(rows) - BACKLOG_BAND_CAP)
    if not shown:
        return "backlog: no project carries an open obligation"
    lines = [_render_backlog_row(r) for r in shown]
    if remainder:
        lines.append(f"+{remainder} more project(s)")
    return "\n".join(lines)


def _render_backlog_row(row: dict[str, Any]) -> str:
    target = f"/{row['target']}" if row.get("target") is not None else ""
    past = f" [{row['past_window']} past window]" if row.get("past_window") else ""
    owners = ", ".join(row.get("oldest_owners") or [])
    return f"{row['project']}: {row['open']}{target} open{past}, oldest: {owners}"


def render_obligation_backlog_text(result: dict[str, Any]) -> str:
    """THE BACKLOG BAND, `--fleet` view: one line per carrying seat instead of
    `render_backlog_text`'s per-project rows, `backlog(fleet=True)`'s own shape, so the
    crunch is visible per body without a hand-run query. Same cap/remainder convention as
    `render_backlog_text` (`BACKLOG_BAND_CAP`), plus a trailing line for
    `unowned`/`operator_owned`/`literal_owner` (hidden at zero: a clean fleet with nothing
    to reassign should read that way). `operator_owned` gets its own count, kept apart
    from `literal_owner` ('operator' is a LEGAL literal owner, not a filing miss), every
    OTHER unresolved owner string is now a NAMED list (`{"owner", "count"}`) rather than a
    bare count, capped at 5 named entries with a remainder fold, so the line points at
    exactly which names to chase."""
    rows = result.get("by_seat") or []
    shown, remainder = rows[:BACKLOG_BAND_CAP], max(0, len(rows) - BACKLOG_BAND_CAP)
    lines = [f"fleet total: {result.get('fleet_total', 0)} open"]
    if shown:
        lines.extend(_render_seat_backlog_row(r) for r in shown)
    else:
        lines.append("  no seat carries an open obligation")
    if remainder:
        lines.append(f"+{remainder} more seat(s)")
    tail = []
    if result.get("unowned"):
        tail.append(f"unowned: {result['unowned']}")
    if result.get("operator_owned"):
        tail.append(f"operator: {result['operator_owned']}")
    literal = result.get("literal_owner") or []
    if literal:
        lit_shown, lit_remainder = literal[:5], max(0, len(literal) - 5)
        named = ", ".join(f"{o['owner']}:{o['count']}" for o in lit_shown)
        if lit_remainder:
            named += f", +{lit_remainder} more"
        tail.append(f"literal, no seat: {named}")
    if tail:
        lines.append("; ".join(tail))
    return "\n".join(lines)


def _render_seat_backlog_row(row: dict[str, Any]) -> str:
    past = f" [{row['past_window']} past window]" if row.get("past_window") else ""
    # a leading `!` marks a CONTESTED oldest item: a note newer than its own last summary
    # correction disputes that headline.
    oldest = ", ".join(f"{'!' if o.get('contested') else ''}{o['id']}"
                       for o in (row.get("oldest") or []))
    return f"  {row['seat']}: {row['open']} open{past}, oldest: {oldest}"


_OCCUPANCY_GLYPH = {"occupied": "●", "cold": "○", "vacant": "·"}


def render_roster_text(rows: list[dict[str, Any]]) -> str:
    """One line per seat, grouped by house (a blank line between houses), an occupancy
    glyph (house-scoped roster): ● occupied, ○ cold (held, nobody live this instant, NOT
    vacant), · vacant (never held). No cap: a fleet's seat count is bounded by the fleet
    itself, not an open-ended query.

    `manager` prints as a trailing `-> <handle>` suffix rather than restructuring this
    house-grouped flat list into a tree indented under each manager's own line: this
    render is already a flat sorted-by-handle list within a house block, and a manager can
    sit in a DIFFERENT house than its worker (a coordinator governing across houses is the
    normal `governed` shape roster() itself documents), so grouping by manager would
    either fight the existing house grouping or require a second axis of nesting for a
    field that's usually absent. A suffix costs one line-format branch and is silent (no
    extra line, no restructuring) when the seat is unmanaged."""
    if not rows:
        return "roster: no active seats"
    by_house: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_house.setdefault(r.get("house") or "(no house)", []).append(r)
    blocks = []
    for house in sorted(by_house):
        lines = [f"{house}:"]
        for r in sorted(by_house[house], key=lambda r: r["handle"] or ""):
            glyph = _OCCUPANCY_GLYPH.get(r["occupancy"], "?")
            holder = f" ({r['holder']})" if r.get("holder") else ""
            governs = ", ".join(r.get("chartered_repos_display") or r.get("chartered_repos") or [])
            tail = f", governs: {governs}" if governs else ""
            manager = f" -> {r['manager']}" if r.get("manager") else ""
            lines.append(f"  {glyph} {r['handle']}{holder}{tail}{manager}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


_MAIL_FYI_ROWS = 15
# the exact act that settles fyi mail; the CLI fills in whose mailbox (--session/--project)
MAIL_ACK_COMMAND = "osiris inbox --ack all-fyi"


def render_mail_text(messages: list[dict[str, Any]]) -> str:
    """One line per message: the ASKS first (they need a reply), then the FYI messages in
    the same shape, capped at `_MAIL_FYI_ROWS` with a "+N more fyi" line, so an inbox that
    holds only fyi still shows who wrote and what (a bare count was all a reader got before,
    with no way to see or settle them). A closing line names the command that acks them."""
    if not messages:
        return "mail: empty"
    asks = [m for m in messages if m.get("grade") == "ask"]
    fyi = [m for m in messages if m.get("grade") != "ask"]
    lines = [_render_mail_row(m, "ask") for m in asks]
    lines += [_render_mail_row(m, "fyi") for m in fyi[:_MAIL_FYI_ROWS]]
    if len(fyi) > _MAIL_FYI_ROWS:
        lines.append(f"+{len(fyi) - _MAIL_FYI_ROWS} more fyi")
    if fyi:
        lines.append(f"{len(fyi)} fyi message(s); to settle them: {MAIL_ACK_COMMAND} "
                     "(or --ack <id,id>)")
    if not lines:
        return "mail: empty"
    return "\n".join(lines)


_MAIL_ROW_CHARS = 100
_MAIL_ASK_CHARS = 400  # an ask needs a decision, so enough of it to see what is asked


def _render_mail_row(m: dict[str, Any], grade: str = "ask") -> str:
    """One line for a message. The body is flattened to a single line and, when it is cut, the
    line says so and how much is missing, so a glance is never mistaken for the whole mail."""
    thread = m.get("thread")
    flat = " ".join((m.get("body") or "").split())
    room = _MAIL_ASK_CHARS if grade == "ask" else _MAIL_ROW_CHARS
    snippet = flat[:room]
    if len(flat) > room:
        snippet += (f" [+{len(flat) - room} more characters: "
                    f"ask Claude to read message {m.get('id')}]")
    return f"{m.get('id')} {grade} from:{m.get('from')} thread:{thread}: {snippet}"


def render_desk_text(desk: dict[str, Any], *, backlog_text: str | None = None) -> str:
    """The operator desk: the backlog view first (all-projects debt pressure, when
    given), then owed/letters headline, then needs_decision/needs_hands/fyi/dimmed/
    miner_guesses each folded to ONE COUNT LINE (never itemized: a card's real text is
    only in the structured receipt, since settling by id needs the ids the collapsed view
    deliberately drops), then `your_queue` itemized one line per thread (the canonical
    debt list, not a summary, kept legible, not collapsed)."""
    lines: list[str] = []
    if backlog_text:
        lines.append(backlog_text)
        lines.append("")
    lines.append(f"owed: {desk.get('owed', 0)}  letters: {desk.get('letters', 0)}")
    for key, label in (("needs_decision", "needs decision"), ("needs_hands", "needs hands"),
                       ("fyi", "fyi")):
        n = len(desk.get(key) or [])
        if n:
            lines.append(f"{label}: {n}")
    dimmed = desk.get("dimmed") or []
    if dimmed:
        lines.append(f"dimmed: {len(dimmed)}")
    guesses = (desk.get("miner_guesses") or {}).get("threads") or []
    if guesses:
        lines.append(f"miner_guesses: {len(guesses)} (not counted in owed)")
    proposals = desk.get("proposals") or {}
    if proposals.get("count"):
        lines.append(f"proposals: {proposals['count']} (miners as last resort, "
                     "accept/reject from the owning seat's own tab)")
    queue = (desk.get("your_queue") or {}).get("threads") or []
    if queue:
        lines.append("your_queue:")
        for t in queue:
            lines.append(f"  {t.get('id')}: {t.get('summary')}")
    if len(lines) == 1:  # only the owed/letters headline, nothing else at all
        lines.append("desk clear")
    return "\n".join(lines)


def render_team_text(rows: list[dict[str, Any]]) -> str:
    """One line per managed seat: live glyph, owe (stale flagged separately when nonzero),
    envelope (unread asks for that seat's current holder). No cap: a manager's own team is
    bounded by who they manage, not an open-ended query."""
    if not rows:
        return "team: manages no seats"
    lines = []
    for r in rows:
        glyph = "●" if r.get("live") else "○"
        owe = f"owe {r['owe']}" + (f" ({r['stale']} stale)" if r.get("stale") else "")
        lines.append(f"{glyph} {r['handle']}: {owe}, envelope {r['envelope']}")
    return "\n".join(lines)


THREADS_BAND_CAP = 30


def render_threads_text(rows: list[dict[str, Any]], project_owned_count: int = 0) -> str:
    """One line per thread, already ordered by the caller (threads()'s own oldest-first
    query): caps and formats only, never reorders. Caps at `THREADS_BAND_CAP`, the
    remainder folded into one trailing count line.

    A leading `!` marks a CONTESTED thread: a note newer than the last summary correction
    disputes this headline, read it as disputed, not as settled fact.

    `project_owned_count` covers obligations in this SAME project whose owner is the
    project's own bare name or empty: invisible to the owner-spelling match above, named
    on their own trailing line so "nothing under MY name" is never read as "nothing open
    here."""
    shown, remainder = rows[:THREADS_BAND_CAP], max(0, len(rows) - THREADS_BAND_CAP)
    if not shown and not project_owned_count:
        return "threads: none open in your name here"
    lines = [f"{'! ' if r.get('contested') else ''}{r['id']} [{r['kind'] or '?'}] "
            f"{r['summary']}" for r in shown] if shown else ["threads: none open in your name here"]
    if remainder:
        lines.append(f"+{remainder} more thread(s)")
    if project_owned_count:
        lines.append(f"+{project_owned_count} project-owned/unowned obligation(s) here, "
                     "owner is this project's own name or empty, not shown above")
    return "\n".join(lines)
