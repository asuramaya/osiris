"""Reading one session's conversation inside the console.

The text comes from Claude Code's own transcript file for that session, found by the session's id
(its job's state file names it), never by "the newest file in the folder". Transcripts reach
hundreds of MB, so nothing here reads a file whole: a page is read backwards from a byte offset in
bounded chunks, and the live tail reads forward from one.

A cursor is the byte offset where a line of the transcript starts, written as a string. A page
holds the items of the lines just before its `before` cursor, newest page first, each page in time
order; `older` is the cursor for the next page back. `latest` is the end of the last whole line
read, which is where the live stream picks up: no gap and no repeat.
"""
from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Iterator
from datetime import datetime
from itertools import takewhile
from pathlib import Path
from typing import Any

from src.orchestrator import asked, line_kinds, said_between
from src.orchestrator.kinds import classify, files_of, run_outcome
from src.orchestrator.said_between import PEER_MARK as PEER_MARK
from src.orchestrator.sent_midway import Midway, about_queue, find_back, settle
from src.orchestrator.step_view import call_view, result_view

PROJECTS = Path.home() / ".claude" / "projects"
CHUNK = 256 * 1024
# A single line this large is a pasted image or a dump: left out, and said so, never parsed.
MAX_LINE = 8 * 1024 * 1024
DETAIL_LIMIT = 4000
# How far past a page to look for the result of a call whose result line comes later.
RESULT_REACH = 4 * 1024 * 1024
# How far behind the end of the file a stream may start: further than this, the page reloads.
AFTER_REACH = 4 * 1024 * 1024
THOUGHT_MAX = 6000      # letters of one thought that are kept
DEFAULT_LIMIT = 60
# How far past a page to look for what the last turn on it goes on to do.
TURN_REACH = 1024 * 1024
MAX_LIMIT = 200

_SESSION_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_JOB_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MACHINE_INSIDE = ("┌─ osiris mail", "<system-reminder>", "<task-notification>")

_TOOL_NAMES = {"Bash": "Command", "Read": "Read", "Edit": "Edit", "MultiEdit": "Edit",
               "Write": "Write", "Grep": "Search", "Glob": "Search", "Agent": "Asked a helper",
               "Task": "Asked a helper", "WebFetch": "Web page", "WebSearch": "Web search",
               "ToolSearch": "Looked up a tool", "Skill": "Skill", "NotebookEdit": "Edit",
               # the harness's own steps in plain words, only those the call itself tells
               "Monitor": "Watch started", "TaskStop": "Stopped a background task",
               "TaskCreate": "Added a task", "TaskUpdate": "Updated a task",
               "TaskList": "Listed the tasks", "TaskGet": "Read a task",
               "TaskOutput": "Read a task's output",
               "ScheduleWakeup": "Set a wake-up", "SendMessage": "Sent a message",
               "ListAgents": "Listed the agents", "EnterWorktree": "Entered a worktree",
               "ExitWorktree": "Left a worktree", "AskUserQuestion": "Asked a question",
               "SendUserFile": "Sent a file", "ReadNotifications": "Read the notifications",
               "CronCreate": "Set a schedule", "CronDelete": "Removed a schedule",
               "CronList": "Listed the schedules", "Workflow": "Ran a workflow",
               "ExitPlanMode": "Finished a plan"}
# a connection's own name in plain words; any other connection is its own name split into words
_TASK_TOOLS = frozenset(
    {"TaskStop", "TaskCreate", "TaskUpdate", "TaskGet", "TaskOutput", "TaskList"})
_CONNECTIONS = {"claude-in-chrome": "Browser", "osiris": "Osiris", "claude-artifacts": "Artifacts"}
# what a connection's tool does, where its own name is not plain; any other tool is its own name
# split into words ("record_decision" is "record decision")
_CONNECTION_ACTS = {
    "claude-in-chrome": {
        "tabs_close_mcp": "close a tab", "tabs_create_mcp": "open a tab",
        "tabs_context_mcp": "list the tabs", "navigate": "go to a page",
        "javascript_tool": "run a script in the page", "read_page": "read the page",
        "get_page_text": "read the page's text", "find": "find something on the page",
        "read_console_messages": "read the page's console",
        "read_network_requests": "read the page's requests", "resize_window": "resize the window",
        "browser_batch": "do several things in the browser", "form_input": "fill in a form",
        "file_upload": "upload a file", "upload_image": "upload a picture",
        "list_connected_browsers": "list the browsers", "select_browser": "choose a browser",
        "switch_browser": "switch browser", "gif_creator": "make a recording",
        "zoom": "zoom in on part of the page", "computer": "use the page",
    },
}
# the act of the browser's `computer` tool is in its call
_COMPUTER_ACTS = {
    "screenshot": "take a picture of the page", "left_click": "click", "right_click": "right-click",
    "double_click": "double-click", "triple_click": "triple-click", "type": "type",
    "key": "press a key", "scroll": "scroll", "scroll_to": "scroll to something",
    "wait": "wait", "hover": "point at something", "zoom": "zoom in on part of the page",
    "left_click_drag": "drag",
}


def _words_of(name: str) -> str:
    """`SubagentHandback` and `record_decision` as words; a name in capitals is left as it is."""
    return re.sub(r"[_\-\s]+", " ", re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", name)).strip()


def connection_of(raw: str) -> tuple[str, str] | None:
    """(connection, tool) of a call `mcp__<connection>__<tool>`, else None."""
    parts = raw.split("__", 2)
    if len(parts) == 3 and parts[0] == "mcp" and parts[1] and parts[2]:
        return parts[1], parts[2]
    return None


def tool_label(raw: str, args: Any = None) -> str:
    """A step's name in plain words: the table for the harness's own tools, "Browser: close a tab"
    for a connection's tool. A tool nobody here knows keeps its own name, split into words."""
    if raw in _TOOL_NAMES:
        return _TOOL_NAMES[raw]
    got = connection_of(raw)
    if got is None:
        return _words_of(raw.split("__")[-1]).capitalize() or "Tool"
    server, tool = got
    who = _CONNECTIONS.get(server) or _words_of(
        re.sub(r"^claude[_-]ai[_-]", "", server)).capitalize()
    act = _CONNECTION_ACTS.get(server, {}).get(tool)
    if server == "claude-in-chrome" and tool == "computer" and isinstance(args, dict):
        act = _COMPUTER_ACTS.get(str(args.get("action") or ""), act)
    return f"{who or 'Connection'}: {act or _words_of(re.sub(r'_mcp$', '', tool)).lower()}"


def _tool_lookup_summary(query: str) -> str:
    """The words of a tool lookup: `select:a,b` names tools, each said as a step is."""
    if query.lower().startswith("select:"):
        names = [n.strip() for n in query[7:].split(",") if n.strip()]
        return _short(", ".join(tool_label(n).lower() if connection_of(n) else n for n in names)
                      .replace(": ", " "), 120) if names else ""
    return query


def find_job(job: str, root: Path | None = None) -> dict[str, Any] | None:
    """The state file of job `job`, or None. The id is checked before it touches a path."""
    from src.orchestrator import home

    if not _JOB_ID.match(job):
        return None
    path = (root or home.JOBS) / job / "state.json"
    try:
        state = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


def newest_copy(root: Path, name: str) -> Path | None:
    """The file `<root>/<folder>/<name>` that was written last. A session has its file under the
    folder it works in, and the file moves when the session changes folders; an older copy can lie
    under another one, and the first that is found may be days old."""
    best: tuple[float, Path] | None = None
    for candidate in root.glob(f"*/{name}"):
        try:
            at = candidate.stat().st_mtime if candidate.is_file() else None
        except OSError:         # it moved while it was looked at
            continue
        if at is not None and (best is None or at > best[0]):
            best = (at, candidate)
    return best[1] if best else None


def find_transcript(state: dict[str, Any], projects: Path | None = None) -> Path | None:
    """The transcript of the session this job is running now: `<projects>/<folder>/<id>.jsonl`
    for the session id in its state file. Matching on the id, not on the folder."""
    sid = str(state.get("sessionId") or "")
    if not _SESSION_ID.match(sid):
        return None
    root = projects or PROJECTS
    named = state.get("linkScanPath")
    if isinstance(named, str) and Path(named).name == f"{sid}.jsonl":
        candidate = Path(named)
        if candidate.parent.parent == root and candidate.is_file():
            return candidate
    return newest_copy(root, f"{sid}.jsonl")


# ---- reading a file without reading the file ---------------------------------------------------


def newest_first(path: Path, end: int) -> Iterator[tuple[int, bytes | None]]:
    """Whole lines that end before byte `end`, newest first, as (start offset, bytes), read in
    chunks of CHUNK from the end. A line over MAX_LINE comes as (start, None): its place is known,
    its text is never held."""
    with path.open("rb") as fh:
        pos = end
        carry = b""         # the front of a line whose start is further back
        skipping = False    # inside a line too long to hold; looking for where it starts
        while pos > 0:
            take = min(CHUNK, pos)
            pos -= take
            fh.seek(pos)
            block = fh.read(take)
            if skipping:
                cut = block.rfind(b"\n")
                if cut < 0:
                    continue
                yield pos + cut + 1, None
                block, skipping = block[:cut], False
            else:
                block += carry
            parts = block.split(b"\n")
            carry = parts[0]
            offset = pos + len(parts[0]) + 1
            found = []
            for part in parts[1:]:
                found.append((offset, part))
                offset += len(part) + 1
            for off, part in reversed(found):
                if part:
                    yield off, (None if len(part) > MAX_LINE else part)
            if len(carry) > MAX_LINE:
                carry, skipping = b"", True
        if skipping:
            yield 0, None
        elif carry:
            yield 0, carry


def lines_forward(
    path: Path, start: int, stop: int | None = None,
) -> Iterator[tuple[int, bytes | None, int]]:
    """Whole lines (ending in a newline) from byte `start`, oldest first, as (start offset, bytes,
    offset of the next line). A half-written last line is left for next time. Stops once a line
    starts at or past `stop`."""
    with path.open("rb") as fh:
        fh.seek(start)
        line_start, length, carry, skipping = start, 0, b"", False
        while stop is None or line_start < stop:
            block = fh.read(CHUNK)
            if not block:
                return
            pieces = block.split(b"\n")
            for i, piece in enumerate(pieces):
                length += len(piece)
                if not skipping:
                    carry += piece
                    if len(carry) > MAX_LINE:
                        carry, skipping = b"", True
                if i == len(pieces) - 1:
                    break
                if stop is not None and line_start >= stop:
                    return
                if length:
                    yield line_start, (None if skipping else carry), line_start + length + 1
                line_start += length + 1
                length, carry, skipping = 0, b"", False


# ---- turning a transcript line into items ------------------------------------------------------


def _short(text: Any, limit: int = 110) -> str:
    flat = re.sub(r"\s+", " ", str(text)).strip()
    return flat if len(flat) <= limit else flat[:limit - 1].rstrip() + "…"


def _cut(text: str, limit: int = DETAIL_LIMIT) -> str:
    if len(text) <= limit:
        return text
    return f"{text[:limit]}\n… (cut, {len(text) - limit} more characters)"


def _blocks(content: Any) -> list[dict[str, Any]]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [b for b in content if isinstance(b, dict)] if isinstance(content, list) else []


_PLAIN_MACHINE = re.compile(
    r"\s*(?:<(?:command-|local-command|system-reminder|task-notification|artifact-content|"
    r"agent-message|cross-session-message)|Project: \S+\s+\[thread:|A private Osiris DM|"
    r"You are \S+ \S*,? ?agent:|"
    r"Stop hook feedback|Caveat:|This session is being continued|\[Request interrupted|"
    r"\[SYSTEM|Base directory for this skill|Another Claude session sent)")


_GENERATED = re.compile(r"\s*You are \S+ \S*,? ?agent:\S+, working ")


_COMMAND = re.compile(r"<command-name>\s*(/?[^<\s]+)\s*</command-name>")
_COMMAND_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)


_INTERPRETERS = {"python", "python3", "node", "bash", "sh", "ruby", "perl", "uv"}
_HEREDOC = re.compile(r"\s*<<-?\s*['\"]?\w+['\"]?.*$")


_LEAD = re.compile(
    r"^(?:(?:cd\s+\S+|export\s+\S+|set\s+\S+|(?:[A-Za-z_]\w*=\S*\s+)*[A-Za-z_]\w*=\S*)"
    r"\s*(?:&&|;)\s*)+")


_SETUP = re.compile(
    r"^(?:cd\s+\S+|export\s+\S+|set\s+\S+|[A-Za-z_]\w*=\S*(?:\s+[A-Za-z_]\w*=\S*)*)$")


def command_line(command: Any) -> str:
    """A shell command in a few plain words when it has no description of its own: its first line
    without the marks of a here-document or a trailing "-" and without a leading `cd dir &&` or a
    variable (a line of nothing else is passed over), the first word and a short rest (the command
    itself, never a guess at its purpose)."""
    lines = []
    for raw in str(command or "").splitlines():
        line = _LEAD.sub("", _HEREDOC.sub("", raw).strip())
        line = re.sub(r"\s+-$", "", line)
        if line and not line.startswith("#"):
            lines.append(line)
    for line in [x for x in lines if not _SETUP.match(x)] + lines:
        words = line.split()
        rest = [w for w in words[1:] if w != "-"]
        if not rest and words[0].rsplit("/", 1)[-1] in _INTERPRETERS:
            rest = ["script"]          # python3 - <<'E' ... : a script typed in, not a file
        return _short(" ".join(words[:1] + rest), 60)
    return ""


_COMMAND_SAID = re.compile(
    r"\s*<local-command-std(?:out|err)>(.*?)</local-command-std(?:out|err)>\s*", re.S)
_TERMINAL = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")


def command_answer(text: str) -> str | None:
    """What a slash command of the harness itself printed, without its tags and terminal colours;
    None when `text` is anything else."""
    m = _COMMAND_SAID.fullmatch(text)
    return _TERMINAL.sub("", m.group(1)).strip() if m else None


def command_words(text: str) -> str:
    """A slash command as the operator typed it: "/mail" and its arguments, not its tags."""
    m = _COMMAND.search(text)
    if not m:
        return ""
    name = m.group(1) if m.group(1).startswith("/") else "/" + m.group(1)
    args = _COMMAND_ARGS.search(text)
    return (name + " " + args.group(1).strip()).strip() if args else name


# What Osiris itself sends when a memory is nearly full; it arrives like typed words but is not
_SELF_COMPACT = re.compile(r"/compact osiris self-compaction at (\d+)%")


def _who_typed(text: str, intent: str, obj: dict[str, Any]) -> str:
    """"you" only for words the operator typed. Claude Code itself says where a user line came from
    (`origin`: a human, a task notification, a peer; `isMeta`; the entry point), and that is used
    when it is there. Only a line with no such record, as in older transcripts, is judged by what
    it looks like: mail, hooks, reminders, the launch brief and other machine text are notes."""
    if _SELF_COMPACT.match(text):
        return "note"
    origin = obj.get("origin")
    if isinstance(origin, dict) and origin.get("kind"):
        # a human origin still covers text the console put in front of them: a mail box a slash
        # command printed, the brief a launched session opens with
        generated = _GENERATED.match(text) or "┌─ osiris mail" in text
        return "note" if origin["kind"] != "human" or generated else "you"
    if obj.get("isMeta"):
        return "note"
    if obj.get("entrypoint") == "sdk-cli":
        return "note"   # driven by a program: reminders, mail nudges and launch prompts
    if (_PLAIN_MACHINE.match(text) or any(m in text for m in _MACHINE_INSIDE)
            or (intent and text.strip() == intent.strip())):
        return "note"
    return "you"


# A picture a transcript carries inside itself (a screenshot an agent was shown, one the operator
# pasted). The list only says it is there ({ref, mime, bytes}); the bytes are read from the one line
# that holds them when the picture is asked for (read_image_ref), never held in a page of items.
IMAGE_TYPES = ((b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
               (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"))
IMAGE_MAX = 8 * 1024 * 1024
_IMAGE_REF = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?$")


def _image_mime(head: bytes) -> str | None:
    for magic, mime in IMAGE_TYPES:
        if head.startswith(magic):
            return mime
    return "image/webp" if head[:4] == b"RIFF" and head[8:12] == b"WEBP" else None


def _image_refs(blocks: list[dict[str, Any]], ref: str, nested: bool) -> list[dict[str, Any]]:
    """The pictures among `blocks` as {ref, mime, bytes}; `ref` is where each can be found again."""
    import base64
    import binascii

    out: list[dict[str, Any]] = []
    for j, block in enumerate(blocks):
        src = block.get("source")
        if block.get("type") != "image" or not isinstance(src, dict) or src.get("type") != "base64":
            continue
        data = str(src.get("data") or "")
        size = len(data) * 3 // 4
        if not data or size > IMAGE_MAX:
            continue
        try:
            mime = _image_mime(base64.b64decode(data[:64] + "=" * (-len(data[:64]) % 4)))
        except (binascii.Error, ValueError):
            mime = None
        if mime:
            out.append({"ref": f"{ref}.{j}" if nested else ref, "mime": mime, "bytes": size})
    return out


def read_image_ref(path: Path, ref: str) -> tuple[bytes, str] | None:
    """The bytes and type of one picture inside a transcript, or None. Only a picture block of
    the line `ref` names; its type is judged by its first bytes, never by what it says it is."""
    import base64
    import binascii

    m = _IMAGE_REF.match(ref)
    if m is None:
        return None
    offset, i, j = int(m.group(1)), int(m.group(2)), m.group(3)
    for _start, raw, _next in lines_forward(path, offset, offset + 1):
        if raw is None:
            return None
        try:
            obj = json.loads(raw)
            blocks = _blocks(obj["attachment"]["prompt"] if obj.get("type") == "attachment"
                             else obj["message"]["content"])
            block = blocks[i]
            if j is not None:
                block = _blocks(block.get("content"))[int(j)]
            src = block["source"]
            if block.get("type") != "image" or src.get("type") != "base64":
                return None
            data = base64.b64decode(str(src["data"]), validate=False)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError, binascii.Error):
            return None
        mime = _image_mime(data[:16])
        return (data, mime) if mime and len(data) <= IMAGE_MAX else None
    return None


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    out = []
    for b in _blocks(content):
        if b.get("type") == "text":
            out.append(str(b.get("text") or ""))
        elif b.get("type") == "image":
            out.append("[an image]")
        elif b.get("type") == "tool_reference":
            out.append(str(b.get("tool_name") or ""))
    return "\n".join(out)


def tool_summary(name: str, args: Any) -> tuple[str, str]:
    """(friendly name, one short plain line) for a call."""
    args = args if isinstance(args, dict) else {}
    shown = tool_label(name, args)
    if name == "ToolSearch" and isinstance(args.get("query"), str):
        return shown, _short(_tool_lookup_summary(args["query"]), 120)
    if connection_of(name) == ("claude-in-chrome", "computer"):
        return shown, _short(args.get("text") or "", 80)     # what was typed or which key
    if name == "Bash":
        # the agent's own description of the command when it gave one, else the first words of the
        # command itself (a guess at its purpose, "Working with git", says nothing a reader can use)
        command = str(args.get("command") or "")
        said = args.get("description") or command_line(command)
        return shown, _short(said, 80)
    if name in _TASK_TOOLS:   # a task's own words, never its number
        return shown, _short(args.get("subject") or args.get("description") or "", 80)
    for key in ("file_path", "path", "notebook_path"):
        if args.get(key):
            return shown, _short(args[key])
    for key in ("pattern", "query", "url", "description", "prompt", "skill", "command"):
        if args.get(key):
            return shown, _short(args[key])
    for value in args.values():
        if isinstance(value, str) and value:
            return shown, _short(value)
    return shown, ""


def _call_detail(name: str, args: Any) -> str:
    if isinstance(args, dict):
        if name == "Bash" and isinstance(args.get("command"), str):
            return str(args["command"])
        try:
            return json.dumps(args, ensure_ascii=False, indent=1)
        except (TypeError, ValueError):
            pass
    return str(args or "")


def parse_line(offset: int, raw: bytes | None, intent: str = "", helper: bool = False) -> tuple[
        list[dict[str, Any]], dict[str, dict[str, Any]]]:
    """(items, results) from one transcript line. `results` maps a call id to
    {ok, text}. Thinking, sub-agent chatter and Claude Code's own bookkeeping give nothing.
    `helper`: this IS a sub-agent's own transcript, where every line is marked as sub-agent's."""
    if raw is None:
        return [{"id": f"{offset}.0", "at": None, "who": "note", "tool": None,
                 "text": "A very large entry was left out here."}], {}
    try:
        obj = json.loads(raw)
    except ValueError:
        return [], {}
    if not isinstance(obj, dict) or (obj.get("isSidechain") and not helper):
        return [], {}
    kind = obj.get("type")
    if line_kinds.name_of(obj) == "attachment/queued_command":
        return _queued(offset, obj, intent), {}
    if kind == "system" and obj.get("subtype") == "compact_boundary":
        # the agent's memory was condensed here: its own line, with what it held before and after
        raw_meta = obj.get("compactMetadata")
        meta: dict[str, Any] = raw_meta if isinstance(raw_meta, dict) else {}
        by = "you" if meta.get("trigger") == "manual" else "itself"
        return [{"id": f"{offset}.0", "at": obj.get("timestamp"), "who": "condense", "text": "",
                 "tool": None, "condensed": {"before": meta.get("preTokens"),
                                             "after": meta.get("postTokens"), "by": by,
                                             **_took(meta)}}], {}
    msg = obj.get("message")
    if kind == "system" and obj.get("subtype") == "local_command":
        # a command the harness answers by itself (/model, /context): never a turn of the agent's,
        # so it and its answer stand on lines of their own
        kind, msg = "user", {"content": obj.get("content")}
    if kind not in ("user", "assistant"):
        return line_kinds.item(offset, obj), {}
    if not isinstance(msg, dict):
        return [], {}
    at = obj.get("timestamp")
    items: list[dict[str, Any]] = []
    results: dict[str, dict[str, Any]] = {}
    synthetic = msg.get("model") == "<synthetic>"
    alone = sum(b.get("type") == "tool_result" for b in _blocks(msg.get("content"))) == 1
    for i, block in enumerate(_blocks(msg.get("content"))):
        btype = block.get("type")
        if btype not in line_kinds.BLOCKS:
            items.append({"id": f"{offset}.{i}", "at": at, "who": "plain", "tool": None,
                          "text": line_kinds.unknown(f"{kind}/{btype}")})
        elif kind == "assistant":
            if btype == "text" and str(block.get("text") or "").strip() and (
                    not synthetic or obj.get("isApiErrorMessage") or obj.get("error")):
                items.append({"id": f"{offset}.{i}", "at": at, "who": "agent",
                              "text": str(block["text"]), "tool": None,
                              **({"failure": True} if synthetic else {})})
            elif btype == "thinking" and str(block.get("thinking") or "").strip():
                # only where the transcript really holds words of it; a sealed block has none
                items.append({"id": f"{offset}.{i}", "at": at, "who": "thought", "tool": None,
                              "text": str(block["thinking"]).strip()[:THOUGHT_MAX]})
            elif btype == "tool_use" and helper and block.get("name") == "SubagentHandback" and \
                    str((block.get("input") or {}).get("message") or "").strip():
                # a helper hands its answer in by this call, not in plain text: the report is
                # what one opens a helper for, so it stands as the helper's own last words
                items.append({"id": f"{offset}.{i}", "at": at, "who": "agent", "tool": None,
                              "text": str(block["input"]["message"]), "report": True})
            elif btype == "tool_use":
                name, summary = tool_summary(str(block.get("name") or ""), block.get("input"))
                detail = _cut(_call_detail(str(block.get("name") or ""), block.get("input")))
                raw_name = str(block.get("name") or "")
                said_to = said_between.outgoing(raw_name, block.get("input"), f"{offset}.{i}")
                items.append({"id": str(block.get("id") or f"{offset}.{i}"), "at": at,
                              "who": "tool", "text": "", **(said_to or {}),
                              "tool": {"name": name, "raw": raw_name, "summary": summary,
                                       "detail": detail, "ok": None,
                                       "view": call_view(raw_name, block.get("input"))
                                       | asked.view(raw_name, block.get("input")),
                                       "files": files_of(raw_name, block.get("input")),
                                       "command": str((block.get("input") or {}).get("command")
                                                      or "") if raw_name == "Bash" else ""}})
        else:
            if btype == "image":
                found = _image_refs([block], f"{offset}.{i}", False)
                if found:
                    who = _who_typed("", intent, obj)
                    items.append({"id": f"{offset}.{i}", "at": at, "who": who,
                                  "text": "", "tool": None, "images": found})
            elif btype == "tool_result":
                shown = _image_refs(_blocks(block.get("content")), f"{offset}.{i}", True)
                said_back = _result_text(block.get("content"))
                results[str(block.get("tool_use_id") or "")] = {
                    "ok": not block.get("is_error"), "text": said_back, "ended": at,
                    # the harness's own record stands once on the line: with several results on
                    # it nobody can say whose it is
                    "view": result_view(obj.get("toolUseResult") if alone else None, said_back)
                    | said_between.answered(obj.get("toolUseResult") if alone else None,
                                            said_back)
                    | asked.answered(obj.get("toolUseResult") if alone else None, said_back,
                                     not block.get("is_error")),
                    **({"images": shown} if shown else {})}
            elif btype == "text" and str(block.get("text") or "").strip():
                text = str(block["text"])
                peer = said_between.received(text, obj.get("origin"))
                if peer:    # another agent's words: never shown as the operator's or a notice
                    items.append({"id": f"{offset}.{i}", "at": at, "who": "peer", **peer,
                                  "tool": None})
                    continue
                said = command_answer(text)
                if said is not None:
                    # the condensing itself has its own line already (compact_boundary)
                    if said and not said.startswith("Compacted"):
                        items.append({"id": f"{offset}.{i}", "at": at, "who": "agent",
                                      "text": said, "tool": None})
                    continue
                typed = command_words(text)
                items.append({"id": f"{offset}.{i}", "at": at,
                              "who": "you" if typed and _who_typed(typed, intent, obj) == "you"
                              else _who_typed(typed or text, intent, obj),
                              "text": typed or text, "tool": None})
    return items, results


def _queued(offset: int, obj: dict[str, Any], intent: str) -> list[dict[str, Any]]:
    """The message an agent was handed in the middle of a turn: the person's own words and
    pictures, without what the harness puts around them. A notice of the system is one here too."""
    got = obj.get("attachment")
    if not isinstance(got, dict):
        return []
    blocks = _blocks(got.get("prompt"))
    text = "\n".join(str(b["text"]) for b in blocks if b.get("type") == "text" and b.get("text"))
    images = [ref for i, b in enumerate(blocks)
              for ref in _image_refs([b], f"{offset}.{i}", False)]
    peer = said_between.received(text, got.get("origin")) or {}
    text = peer.get("text") or command_words(text) or text
    who = "peer" if peer else "note" if got.get("commandMode") != "prompt" else _who_typed(
        text, intent, {**obj, "origin": got.get("origin")})
    if not (text.strip() or images):
        return []
    return [{"id": f"{offset}.0", "at": got.get("timestamp") or obj.get("timestamp"), "who": who,
             "text": text, "tool": None, **peer,
             **({"images": images} if images else {})}]


def follow_queue(path: Path, intent: str, helper: bool) -> Midway:
    """What reads the messages sent in the middle of a turn, for one record."""
    def back(offset: int, text: str, sent: float | None) -> dict[str, Any] | None:
        near = takewhile(lambda x: x[0] > offset - RESULT_REACH, newest_first(path, offset))
        return find_back(near, follow, text, sent)

    follow = Midway(lambda off, raw: parse_line(off, raw, intent, helper),
                    lambda text: "peer" if said_between.received(text) else _who_typed(
                        text, intent, {}),
                    back)
    return follow


def _fold(item: dict[str, Any], result: dict[str, Any]) -> None:
    """Put a call's result into the call: ok, and the result under the call's detail."""
    tool = item["tool"]
    tool["ok"] = result["ok"]
    text = result["text"]
    tool["view"] = {**tool.get("view", {}), **result.get("view", {})}
    tool["ended"] = result.get("ended")
    tool["detail"] = _cut(f"{tool['detail']}\n\n{text}" if text else tool["detail"])
    if result.get("images"):
        tool["images"] = result["images"]
    ran = run_outcome(tool.get("command") or "", result["ok"], text)
    if ran is not None:
        tool["test"] = ran


def _results_ahead(
    path: Path, start: int, wanted: set[str], helper: bool = False,
) -> dict[str, dict[str, Any]]:
    """Results for calls whose result line is past the page, looked for within RESULT_REACH."""
    found: dict[str, dict[str, Any]] = {}
    for off, raw, _next in lines_forward(path, start, start + RESULT_REACH):
        if raw is None or b'"tool_result"' not in raw:
            continue
        _, res = parse_line(off, raw, helper=helper)
        found.update({k: v for k, v in res.items() if k in wanted})
        if wanted <= found.keys():
            break
    return found


def _turn_goes_on(path: Path, end: int, intent: str = "", helper: bool = False) -> str | None:
    """What the turn that was cut by `end` goes on to do: "step", "text", or None when the turn (or
    the transcript) ends there. Looked for within TURN_REACH, never further."""
    found: str | None = None
    for off, raw, _next in lines_forward(path, end, end + TURN_REACH):
        if about_queue(raw):
            continue               # a message sent in the middle of a turn does not end it
        its, _ = parse_line(off, raw, intent, helper)
        for it in its:
            if it["who"] in ("you", "peer"):
                return found
            if it["who"] == "tool":
                return "step"
            if it["who"] == "agent":
                found = "text"
    return found


def read_page(
    path: Path, *, before: int | None = None, limit: int = DEFAULT_LIMIT, intent: str = "",
    helper: bool = False,
) -> dict[str, Any]:
    """One page, newest first by page and oldest first inside it: `items`, `older` (cursor or
    None) and `latest`. Reads only the bytes the page needs."""
    limit = max(1, min(limit, MAX_LIMIT))
    size = path.stat().st_size
    end = size if before is None else max(0, min(before, size))
    # the end of the last whole line: a half-written final line is not part of any page
    if before is None and end > 0:
        with path.open("rb") as fh:
            fh.seek(end - 1)
            if fh.read(1) != b"\n":
                end = _last_newline_end(path, end)
    latest = end if before is None else size
    lines: list[tuple[int, bytes | None]] = []
    results: dict[str, dict[str, Any]] = {}
    count = 0
    oldest = end
    for off, raw in newest_first(path, end):
        its, res = parse_line(off, raw, intent, helper)
        results.update({k: v for k, v in res.items() if k not in results})
        oldest = off
        if its or about_queue(raw):
            lines.append((off, raw))
            count += sum(i["who"] not in ("plain", "recap", "thought") for i in its)
        if count >= limit:
            break
    items = _in_order(path, lines, end, follow_queue(path, intent, helper))
    unresolved = {it["id"] for it in items if it["who"] == "tool" and it["id"] not in results}
    if unresolved:
        results.update(_results_ahead(path, end, unresolved, helper))
    for it in items:
        if it["who"] == "tool" and it["id"] in results:
            _fold(it, results[it["id"]])
    _name_asker(items)
    items = line_kinds.once(items, before is None)
    _time_thoughts(items)
    classify_said(items, _turn_goes_on(path, end, intent, helper))
    return {"items": items, "older": str(oldest) if oldest > 0 and count >= limit else None,
            "latest": str(latest)}


def _took(meta: dict[str, Any]) -> dict[str, int]:
    """How long the condensing held the agent up; none where it was made beside its work."""
    ms = meta.get("durationMs")
    return {"ms": ms} if isinstance(ms, int) and not meta.get("precomputed") else {}


def _name_asker(items: list[dict[str, Any]]) -> None:
    """The line of a condensing says only that it was asked for by hand. The command itself is
    written a few lines after it, and names Osiris where Osiris sent it."""
    for n, it in enumerate(items):
        if it["who"] != "condense" or it["condensed"].get("by") != "you":
            continue
        for later in items[n + 1:n + 8]:
            if m := _SELF_COMPACT.match(str(later.get("text") or "")):
                it["condensed"].update(by="osiris", at=int(m.group(1)))
                break


def _time_thoughts(items: list[dict[str, Any]]) -> None:
    """How long a thought took: the time since the line before it, when both are dated and it is
    under ten minutes. Nothing is said when the page holds nothing before it."""
    prev: datetime | None = None
    for it in items:
        at = _when_of(it.get("at"))
        if it["who"] == "thought" and at and prev:
            secs = (at - prev).total_seconds()
            if 0 < secs < 600:
                it["seconds"] = round(secs)
        if at:
            prev = at


def _when_of(raw: Any) -> datetime | None:
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")) if raw else None
    except ValueError:
        return None


def _in_order(
    path: Path, lines: list[tuple[int, bytes | None]], end: int, follow: Midway,
) -> list[dict[str, Any]]:
    """The items of these lines (given newest first), oldest first. A message that still waits at
    the end of the page is followed further, within RESULT_REACH: an earlier page must say the same
    of it as the newest one did."""
    events = [e for off, raw in reversed(lines) for e in follow.feed(off, raw)[0]]
    if follow.open:
        for off, raw, _next in lines_forward(path, end, end + RESULT_REACH):
            if not (follow.open or follow.taken):
                break
            if raw is not None:
                events += [e for e in follow.feed(off, raw)[0] if e[0] == "update"]
    return settle(events)


def classify_said(items: list[dict[str, Any]], continues: str | None = None) -> None:
    """`classify`, for a list that also holds messages sent in the middle of a turn. Such a message
    ends no turn: what the agent wrote before it is not its answer because of it."""
    midway = [i for i in items if "midway" in i]
    turns = [i for i in items if i["who"] == "turn"]
    for i in turns:
        i["who"] = "you"
    classify([i for i in items if "midway" not in i], continues)
    for i in turns:
        i.update(who="turn", kind="turn")
    for i in midway:
        i["kind"] = "operator" if i["who"] == "you" else "peer"


def _last_newline_end(path: Path, end: int) -> int:
    """The byte after the last newline before `end` (0 when there is none in the last 8 MB)."""
    with path.open("rb") as fh:
        start = max(0, end - MAX_LINE)
        fh.seek(start)
        block = fh.read(end - start)
    cut = block.rfind(b"\n")
    return start + cut + 1 if cut >= 0 else 0


def events_after(path: Path, after: int, intent: str = "", helper: bool = False,
                 follow: Midway | None = None, stop: int | None = None) -> tuple[
        list[tuple[str, dict[str, Any], int]], int]:
    """What happened in whole lines at or past `after`, in line order: ("item", item, cursor) and
    ("update", {id, ok, text}, cursor). Each carries the cursor to resume from after IT: the end of
    its own line, or for all but the last item of a line, that line's start (a repeat of the same
    ids is harmless, a lost item is not). Also the cursor past everything read. A message sent in
    the middle of a turn gives ("sent", {id, midway or gone, ...}, cursor) when more is known of it.
    `follow` is kept by a caller that comes back for what is new; without it earlier lines are
    looked up when they are needed. `stop`: no line is begun at or past this place."""
    events: list[tuple[str, dict[str, Any], int]] = []
    cursor = after
    follow = follow or follow_queue(path, intent, helper)
    for off, raw, nxt in lines_forward(path, after, stop):
        found, res = follow.feed(off, raw)
        found = [(kind, body) for kind, body in found if kind != "item" or not body.get("gone")]
        classify_said([body for _, body in found if "who" in body])
        for n, (kind, body) in enumerate(found):
            events.append(("item" if kind == "item" else "sent", body,
                           nxt if n == len(found) - 1 else off))
        for call, result in res.items():
            events.append(("update", {"id": call, **result}, nxt))
        cursor = nxt
    _name_asker([body for kind, body, _ in events if kind == "item"])
    return events, cursor


def read_after(path: Path, after: int, intent: str = "") -> tuple[
        list[dict[str, Any]], dict[str, dict[str, Any]], int]:
    """New items and results from whole lines at or past `after`, and the next cursor."""
    events, cursor = events_after(path, after, intent)
    return ([e for k, e, _ in events if k == "item"],
            {e["id"]: {"ok": e["ok"], "text": e["text"]} for k, e, _ in events if k == "update"},
            cursor)


def describe(state: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
    """The header fields, taken from the same row GET /home gives for the session."""
    return {k: (row or {}).get(k) for k in ("id", "name", "project", "state", "can", "url")} | {
        k: row[k] for k in ("condensing", "since", "asked") if row and k in row}


def parse_cursor(value: str | None) -> int | None:
    if value is None or value == "":
        return None
    try:
        n = int(value)
    except ValueError:
        raise ValueError("That position is not one this page gave.") from None
    if n < 0:
        raise ValueError("That position is not one this page gave.")
    return n


def at_of(state: dict[str, Any]) -> datetime | None:
    from src.orchestrator.home import _when

    return _when(state.get("updatedAt"))


async def header(
    pool: Any, job: str, state: dict[str, Any],
    list_sessions: Callable[[], Awaitable[list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """id, name, project, state, can and url for one session, exactly as GET /home gives them:
    the same row, built by the same function. A stopped or finished session is still described,
    however long ago it ended."""
    from src.orchestrator import home
    from src.orchestrator.harness_process import roster_strict
    from src.orchestrator.trigger import HarnessListUnreadable

    try:
        listed: list[dict[str, Any]] | None = await (
            list_sessions or roster_strict)()
    except HarnessListUnreadable:
        listed = None
    projects, _lines = await home._mounted_jobs(pool)
    agents = await home._agent_objects(pool)
    now = at_of(state) or datetime.now().astimezone()
    # "now" is the session's own last change, so a session that ended days ago is still listed
    for row in home.sessions(listed, {job: state}, projects, now, agents):
        if row["id"] == job:
            return describe(state, row)
    return describe(state, None) | {"id": job}
