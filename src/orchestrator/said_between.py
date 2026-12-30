"""What agents say to each other in a conversation, and the files an agent hands to the person.

A harness wraps the words one session sends another in a frame of tags with warnings around it, and
writes them down in up to three places: where they were sent (the queue), where they were read in
the middle of a turn (an attachment), or as a line of their own when they begin a turn. The reader
of a conversation should see who said what, so here the frame is taken off and the words get a
title. What an agent sends to another is a tool call; it gets the same shape:

  received   {"from", "text", "title", "helper"?}
  sent       {"out": "sent", "to"?, "text", "title"}
  files      {"out": "files", "text" (the caption), "files": [{"name", "path", "kind", "ref",
              "why"?}]}

`kind` of a file is picture, video or file, by its name alone; whether it may be read, and what it
really is, is judged when it is asked for (sent_files.py).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.orchestrator.chat_files import forbidden

# What the console puts in front of words another agent sent a session; the reader sees the
# agent's name instead (home_actions.peer_words writes it, this reads it back)
PEER_MARK = re.compile(r"^\(from ([^,()\n]{1,60}), an agent, not the operator\) ")
PICTURES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".avif", ".svg")
VIDEOS = (".mp4", ".webm", ".mov")
TITLE = 160

_FRAME = re.compile(
    r"\s*(?:Another Claude session sent a message:\s*)?"
    r"<(cross-session-message|agent-message)\b([^>]*)>\n?(.*)\n?</\1>", re.S)
_NAME = re.compile(r"\bfrom-name=\"([^\"]*)\"")
_REMINDER = re.compile(r"<system-reminder>.*?(?:</system-reminder>|\Z)", re.S)
# the harness's own note that relayed words may be someone else's: said to the agent, not by one
_RELAYED = re.compile(
    r"[ \t]*<artifact-content-authored-by-others/>\n[ \t]*(?:The session|This agent)[^\n]*\n?")
_HANDED_BACK = re.compile(r"\s*\[Subagent hand-back\][^\n]*The report follows:\n(.*)\Z", re.S)
_HELPER_ID = re.compile(r"a[0-9a-f]{12,}")
_GENERATION = re.compile(r"\s+[IVXLCDM]+$")
_END = re.compile(r"[.!?][\"')\]]*(?=\s)")
_LISTED = re.compile(r"(?:[-*]|\d+[.)])\s")
_NOT_AN_END = re.compile(
    r"(?:\b(?:e\.g|i\.e|etc|vs|cf|ca|no|nr|approx)|\b[A-Za-z]|^\s*\d+)\.$", re.I)


def title_of(text: str) -> str:
    """The first sentence, on one line and without marks of Markdown. A sentence of a word or two
    ("Yes.") says too little to be a title: the next one stands with it."""
    first = next((p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()), "")
    lines = [ln.strip() for ln in first.split("\n")]
    if re.match(r"#{1,6}\s", lines[0]):
        lines = lines[:1]
    listed = next((n for n, ln in enumerate(lines) if n and _LISTED.match(ln)), None)
    lines = lines[:listed]                   # a list under a sentence is not part of it
    line = " ".join(" ".join(lines).split())
    line = re.sub(r"^(?:#{1,6}\s+|[-*]\s+|>\s*)", "", line).replace("**", "").replace("`", "")
    for m in _END.finditer(line):
        said = line[:m.end()]
        if len(said.split()) >= 4 and not _NOT_AN_END.search(said):
            line = said
            break
    if len(line) <= TITLE:
        return line
    return line[:TITLE].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def received(text: str, origin: Any = None) -> dict[str, Any] | None:
    """What another agent said to this one, or None when these are not an agent's words. `origin`
    is the harness's own record of who a line came from; older lines and the queue have none and
    are known by their frame. What a person typed is theirs, whatever it looks like."""
    by = origin if isinstance(origin, dict) else {}
    if by.get("kind") not in (None, "peer"):
        marked = PEER_MARK.match(text)       # an agent spoke through the console, as a person does
        return _message(marked[1], text[marked.end():]) if marked else None
    m = _FRAME.match(text)
    if m is None:
        marked = PEER_MARK.match(text)
        if marked:
            return _message(marked[1], text[marked.end():])
        return _message(str(by.get("name") or ""), text) if by else None
    named = _NAME.search(m[2])
    body = _RELAYED.sub("", m[3])
    report = _HANDED_BACK.match(body)
    if report:                               # every line of a report was moved in by two spaces
        body = _RELAYED.sub("", re.sub(r"(?m)^  ", "", report[1]))
    helper = m[1] == "agent-message"
    name = str(by.get("name") or "") or (named[1] if named else "")
    return _message(name, body, helper)


_TAG = re.compile(r"^\[[^\]]*\]\s*")
_KIND = re.compile(r"\s+agent$", re.IGNORECASE)


def _called(name: str) -> str:
    """The name alone: a tag before it ("[MH] Ada agent") and the word "agent" after it are the
    harness's frame, not the name; what is left is kept only if something is."""
    bare = _KIND.sub("", _TAG.sub("", name.strip())).strip()
    return bare or name.strip()


def _message(name: str, body: str, helper: bool = False) -> dict[str, Any]:
    text = _REMINDER.sub("", body).strip()
    return {"from": _called(name) or ("A helper" if helper else "An agent"), "text": text,
            "title": title_of(text), **({"helper": True} if helper else {})}


def plain(text: str) -> str:
    """The words alone, whatever frame they came in: two records of one message agree in these."""
    got = received(text)
    return got["text"] if got else text


def _to(value: Any) -> str | None:
    """Who a message went to, in words; None where the call names only a number."""
    to = str(value or "").strip()
    if not to or re.match(r"(?:agent|seat|uds|bridge):", to):
        return None
    if _HELPER_ID.fullmatch(to):
        return "a helper"
    return "the operator" if to == "operator" else to


def outgoing(name: str, args: Any, ref: str) -> dict[str, Any] | None:
    """What a tool call says to someone, or None for a call that is a step like any other."""
    args = args if isinstance(args, dict) else {}
    if name == "SendUserFile":
        paths = args.get("files")
        paths = [paths] if isinstance(paths, str) else paths if isinstance(paths, list) else []
        files = [_file(str(p), f"{ref}.{n}") for n, p in enumerate(paths) if str(p).strip()]
        return {"out": "files", "text": str(args.get("caption") or "").strip(), "files": files}
    by_mail = name.startswith("mcp__") and name.endswith("__send")
    if name != "SendMessage" and not by_mail:
        return None
    said = args.get("message") or args.get("body") or args.get("content")
    if not said:
        return None
    text = said if isinstance(said, str) else json.dumps(said, ensure_ascii=False, indent=1)
    to = _to(args.get("to_agent")) or _to(args.get("to")) or _to(args.get("recipient"))
    summary = " ".join(str(args.get("summary") or "").split())
    return {"out": "sent", **({"to": to} if to else {}), "text": text.strip(),
            "title": summary or title_of(text)}


def sent_forbidden(path: Path, home: Path, root: Path | None = None) -> str | None:
    """Why a picture or video that was sent is not shown: the rules of the file viewer, with one
    place opened. An agent works in a folder of its own under ~/.osiris/seats and sends what it
    made there; that folder is judged as a home is, so keys and sign-ins inside stay closed."""
    seats = home / ".osiris" / "seats"
    if seats in path.parents and path.parent != seats:
        return forbidden(path, seats / path.relative_to(seats).parts[0], root)
    return forbidden(path, home, root)


def _file(path: str, ref: str) -> dict[str, Any]:
    low = path.lower()
    kind = "picture" if low.endswith(PICTURES) else "video" if low.endswith(VIDEOS) else "file"
    try:
        why = (forbidden if kind == "file" else sent_forbidden)(Path(path), Path.home())
    except (OSError, ValueError):
        why = "Its path cannot be read."
    return {"name": path.rstrip("/").rsplit("/", 1)[-1] or path, "path": path, "kind": kind,
            "ref": ref, **({"why": why} if why else {})}


def answered(done: Any, text: str) -> dict[str, Any]:
    """What the result of such a call adds to its view: who a reply went to, that it was refused
    although the call itself went well, and how big the files are that were sent."""
    view: dict[str, Any] = {}
    if isinstance(done, dict) and isinstance(done.get("attachments"), list):
        sizes = {str(a.get("path")): {
            "size": a.get("size"), "width": a.get("image_width"), "height": a.get("image_height")}
            for a in done["attachments"] if isinstance(a, dict)}
        if sizes:
            view["sizes"] = sizes
    head = text[:40].replace(" ", "")
    if head.startswith(('{"sent":', '{"success":', '{"error":')):
        try:
            said = json.loads(text)
        except ValueError:
            return view
        seat = said.get("seat")
        to = _GENERATION.sub("", seat) if isinstance(seat, str) else _to(said.get("to"))
        if said.get("sent") and to:
            view["sent_to"] = to
        if isinstance(said.get("sent"), int):
            view["sent_id"] = said["sent"]
        if said.get("success") is False or (said.get("error") and not said.get("sent")):
            view["refused"] = True
    return view
