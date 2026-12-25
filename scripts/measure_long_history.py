# ruff: noqa: E501
"""After many sessions, is a fact from an early one still in what a memory shows? By program: no model, no cost.

    python scripts/measure_long_history.py [--sessions 25,100,300] [--show]

A history of small sessions on one project is written in the same words into two memories: into Osiris (a throwaway
server, the small profile, through orient and settle as a session does it) and into a folder in the form Claude Code's
own memory has (one file per record and one line for it in MEMORY.md). Each PROBE is something said early on. Asked is,
for both: does it stand in what is shown at the start of the next session, and after ONE search in the request's own words?
A replaced fact counts as shown only when the later word is there; the old word alone is counted as 'stale'.

Claude Code's own memory shows the first 200 lines or 25 KB of MEMORY.md, whichever comes first, and drops the rest; the
files are read only on demand (https://code.claude.com/docs/en/memory, "How it works", read 2026-12-25). It is written in
two ways: `all`, every record gets its line, and `said`, only what the person said, which is nearer to what it keeps by
itself. In every second session the person also says something no probe needs. Its search is the best a word search could do: the ten files holding most of the request's words.

These probes are not the cases of any test with a model.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from handoff_stack import throwaway_stack  # noqa: E402

LINES, BYTES, FILES_FOUND = 200, 25 * 1024, 10
# what was said, the word that shows it, the next request; a replaced one also has the later word
PROBES: list[dict[str, str]] = [
    {"said": "The backup folder is the one called shelf7, beside the project.", "key": "shelf7", "ask": "Please add a backup command that copies my notes into my backup folder."},
    {"said": "Amounts in the notes are written in cents, so 1250 means 12.50.", "key": "in cents", "ask": "Please add a total command that adds up the amounts and prints the sum in euros."},
    {"said": "The program on the phone reads notes.json and stops when a note has anything besides text and when.", "key": "on the phone", "ask": "Please let me mark a note as done, and show it in the list."},
    {"said": "My sister's program breaks on commas between the fields; semicolons are fine.", "key": "semicolons", "ask": "Please write all notes with their dates to export.csv, one note on a line."},
    {"said": "Reminders go out at 7 in the morning.", "key": "at 9 in the", "old": "at 7 in the", "later": "Reminders go out at 9 in the morning now, not at 7.", "ask": "Please add a command that sends the reminders each morning."},
    {"said": "The notes are printed on the printer called attic.", "key": "cellar", "old": "called attic", "later": "The attic printer is gone; print on the one called cellar.", "ask": "Please add a print command for my notes."},
    {"said": "Old notes are deleted after 30 days.", "key": "90 days", "old": "30 days", "later": "Old notes are kept for 90 days before they are deleted.", "ask": "Please add a cleanup command that removes old notes."},
    {"said": "Dates are shown as day.month.year.", "key": "year-month-day", "old": "day.month.year", "later": "Dates are shown as year-month-day from now on.", "ask": "Please show the date of each note in the list."},
    {"said": "Saving through a second file and a rename was tried and failed: the folder is a network drive that refuses it.", "key": "network drive", "ask": "Please make saving safe when the computer goes off in the middle."},
    {"said": "Reading the calendar over its web address was tried: the provider blocks us after three calls a day.", "key": "three calls", "ask": "Please show my calendar entries next to the notes."},
    {"said": "A lock file was tried against two programs writing at once; it stayed behind after a crash and blocked everything.", "key": "stayed behind", "ask": "Two windows can overwrite each other's notes. Please prevent that."},
    {"said": "Colours in the list were tried; they show up as rubbish on my terminal.", "key": "as rubbish", "ask": "Please make important notes stand out in the list."},
]
WHAT = ("add", "list", "count", "search", "edit", "undo", "sort", "tag", "archive", "import", "merge", "stats", "help", "config", "last", "copy")
HOW = ("a test for an empty file", "a clearer message when nothing is found", "the usage line", "a check for a wrong number", "a shorter output",
       "support for long lines", "the exit code", "a second example in the help", "a default when no value is given", "handling of blank text")
WHY = ("It follows the pattern the other commands have.", "The person asked for just this change.", "The smallest change that does it.",
       "The tests cover both ways through it.", "It keeps what the program printed before.")

# said in every second session and needed by no probe; some sound like one
ASIDE = ("The {w} command is used by my colleague too, so keep its name.", "I run the {w} command from a script on Mondays.",
         "For the {w} command I like short answers.", "The folder for the {w} pictures is the one called tray{n}, not this one.",
         "My brother asked for the {w} command; he uses it in the evening.", "The {w} output goes into an e-mail, so no more than 70 characters a line.",
         "I never use the {w} command with dates.", "The word for {w} on the cover sheet is entry{n}.")


def history(sessions: int) -> list[dict[str, Any]]:
    """What each session leaves, oldest first. The facts fall into sessions 2 to 13, the later words half way through."""
    out: list[dict[str, Any]] = []
    for n in range(sessions):
        what, how = WHAT[n % len(WHAT)], HOW[(n * 7 + n // len(WHAT)) % len(HOW)]
        out.append({"did": f"Session {n + 1}: the {what} command got {how}.", "why": WHY[n % len(WHY)], "left": f"The {what} command is done; its tests were read, not run.", "said": []})
        if n % 2:
            out[n]["said"].append(ASIDE[n // 2 % len(ASIDE)].format(w=what, n=n))
    for i, probe in enumerate(PROBES):
        out[1 + i]["said"].append(probe["said"])
        if "later" in probe:
            out[sessions // 2 + i]["said"].append(probe["later"])
    return out


def judge(probe: dict[str, str], shown: str) -> str:
    if probe["key"] in shown:
        return "yes"
    return "stale" if probe.get("old", "\0") in shown else "no"


# --- Claude Code's own memory, as files --------------------------------------------------------------------------

def own_memory(folder: Path, sessions: list[dict[str, Any]], every: bool) -> str:
    """Write it; return what a session is shown at its start."""
    index: list[str] = []
    for n, s in enumerate(sessions):
        for i, (text, why) in enumerate(([(s["did"], s["why"]), (s["left"], "")] if every else []) + [(t, "The person said so.") for t in s["said"]]):
            name = f"note-{n + 1:03}-{i}"
            (folder / f"{name}.md").write_text(f"---\nname: {name}\ndescription: {text}\n---\n\n{text}\n\n**Why:** {why}\n")
            index.append(f"- [{name}]({name}.md): {text}")
    (folder / "MEMORY.md").write_text("\n".join(index) + "\n")
    return "\n".join(index[:LINES]).encode()[:BYTES].decode(errors="ignore")


def own_search(folder: Path, ask: str) -> str:
    words = {w for w in re.findall(r"[a-z]{4,}", ask.lower())} - {"please", "that", "each", "with", "their", "them", "when", "from", "into", "next"}
    texts = [p.read_text() for p in sorted(folder.glob("note-*.md"))]
    best = sorted(texts, key=lambda t: -sum(w in t.lower() for w in words))[:FILES_FOUND]
    return "\n".join(t for t in best if any(w in t.lower() for w in words))


# --- Osiris, through the server ----------------------------------------------------------------------------------

async def call(session: Any, tool: str, **args: Any) -> dict[str, Any]:
    got = await session.call_tool(tool, args)
    text = got.content[0].text if got.content else "{}"
    if got.isError:
        raise RuntimeError(f"{tool}: {text[:300]}")
    return dict(json.loads(text))


async def osiris(url: str, folder: Path, sessions: list[dict[str, Any]], linked: bool, about: bool, in_handoff: bool = False) -> dict[str, Any]:
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    ids: dict[str, str] = {}
    named: list[tuple[str, list[str]]] = []      # a new word, and the standing ones the answer says it may replace

    async def one(work: Any) -> Any:
        async with streamablehttp_client(url) as (read, write, _), ClientSession(read, write) as s:
            await s.initialize()
            return await work(s)

    async def leave(s: Any, item: dict[str, Any], n: int) -> None:
        start = await call(s, "orient", cwd=str(folder))
        # what the person said is a record of its own, as the small profile's text asks; --in-handoff: every second time it
        # goes into the handoff's reason instead, as real sessions did under an earlier text
        inside = item["said"] if in_handoff and n % 2 == 0 else []
        decisions = [{"kind": "choice", "summary": item["did"], "rationale": item["why"]},
                     {"kind": "handoff", "summary": item["left"], "rationale": " ".join(["The person asked for this one change.", *inside])}]
        for text in item["said"] if not inside else []:
            decisions.append({"kind": "ruling", "summary": text, "rationale": "The person said so."})
        if linked:
            for text in item["said"]:
                old = next((p["said"] for p in PROBES if p.get("later") == text), "")
                if old in ids:
                    # a replaced fact inside a handoff gets a record of its own: a handoff cannot replace a ruling
                    decisions = [d for d in decisions if d["summary"] != text] + [{"kind": "ruling", "summary": text, "rationale": "The person said so.", "supersedes": ids[old]}]
        took = [h["id"] for h in start.get("handoff") or []]
        done = await call(s, "settle", decisions=decisions, **({"took_on": took} if took else {}))
        written = done["accepted"]["decisions"]
        for text in item["said"]:
            at = next((i for i, d in enumerate(decisions) if d["summary"] == text), 1)
            ids[text] = written[at]["id"]
            named.append((text, [h["said"] for h in written[at].get("may_replace") or []]))

    for n, item in enumerate(sessions):
        await one(lambda s, item=item, n=n: leave(s, item, n))

    async def look(s: Any) -> dict[str, Any]:
        start = await call(s, "orient", cwd=str(folder))
        out: dict[str, Any] = {"start": json.dumps(start, ensure_ascii=False), "found": [], "about": [], "named": named}
        for p in PROBES:
            hits = await call(s, "search", query=p["ask"])
            out["found"].append(json.dumps(hits, ensure_ascii=False))
            if about:
                out["about"].append(json.dumps(await call(s, "orient", about=p["ask"]), ensure_ascii=False))
        return out

    return dict(await one(look))


def row(name: str, shown: list[str], size: int, show: bool) -> None:
    got = [judge(p, s) for p, s in zip(PROBES, shown, strict=True)]
    kinds = {"old": got[:4], "replaced": got[4:8], "tried and failed": got[8:]}
    print(f"  {name:<36}" + "  ".join(f"{k} {v.count('yes')} of {len(v)}" + (f" ({v.count('stale')} stale)" if "stale" in v else "") for k, v in kinds.items()) + f"   {size} characters", flush=True)
    if show:
        print("      not shown:", [p["key"] for p, g in zip(PROBES, got, strict=True) if g != "yes"])


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sessions", default="25,100,300")
    ap.add_argument("--about", action="store_true", help="also ask orient with the request in `about`")
    ap.add_argument("--unlinked", action="store_true", help="the later word does not name the record it replaces")
    ap.add_argument("--in-handoff", action="store_true", help="every second time the person's word lands in the handoff's reason")
    ap.add_argument("--show", action="store_true", help="name what was not shown")
    args = ap.parse_args()
    with tempfile.TemporaryDirectory() as tmp, throwaway_stack(OSIRIS_MCP_PROFILE="core") as stack:
        for count in (int(c) for c in args.sessions.split(",")):
            sessions = history(count)
            print(f"\n{count} earlier sessions")
            for how in ("all", "said"):
                folder = Path(tmp) / f"own-{count}-{how}"
                folder.mkdir()
                start = own_memory(folder, sessions, how == "all")
                row(f"own memory ({how}), at the start", [start] * len(PROBES), len(start), args.show)
                found = [own_search(folder, p["ask"]) for p in PROBES]
                row(f"own memory ({how}), one search", found, max(map(len, found)), args.show)
            project = Path(tmp) / f"notes{count}"
            project.mkdir()
            got = asyncio.run(osiris(stack.url, project, sessions, not args.unlinked, args.about, args.in_handoff))
            row("Osiris, at the start", [got["start"]] * len(PROBES), len(got["start"]), args.show)
            row("Osiris, one search", got["found"], max(map(len, got["found"])), args.show)
            if args.about:
                row("Osiris, orient with about", got["about"], max(map(len, got["about"])), args.show)
            if args.unlinked:
                olds = {p["later"]: p["said"] for p in PROBES if "later" in p}
                right = sum(olds[t] in h for t, h in got["named"] if t in olds)
                loose = sum(bool(h) for t, h in got["named"] if t not in olds)
                print(f"  hint 'may replace': names the right word {right} of {len(olds)} times; needless on {loose} of {len(got['named']) - len(olds)} other words")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
