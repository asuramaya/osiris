# ruff: noqa: E501
"""The small profile of the Osiris MCP server: eleven tools, worded for a model new to Osiris.
Off by default (setting `osiris_mcp_profile`, env OSIRIS_MCP_PROFILE, "full" or "core").

It is a view, not a second server: the same functions answer, the same graph is written. The profile only
(1) lists these eleven tools to a client, each with its own short description and only the parameters a
newcomer needs, and (2) refuses any other tool by name. With the setting at "full" nothing here runs.

The record types the tools cover: Project, Agent, Decision (kind ruling, finding or handoff), Promise
(an open thread: obligation, question or task) and Evidence (the `grounds` of a decision). Real use of the
whole server over a week, from `tool_traffic`, picked the first nine, and a small install's agents need mail too (send, inbox): see the decision recorded with this change.
"""
from __future__ import annotations

import re
from typing import Any

PROFILES = ("full", "core")
ALIASES = {"acknowledge": "ack_handoff"}   # the name a client sees -> the real tool that answers


def real_name(name: str) -> str:
    return ALIASES.get(name, name)


def check_profile(value: str) -> str:
    """The setting's value, or a refusal to start that says what is wrong (never a silent fall back to full)."""
    if value not in PROFILES:
        raise SystemExit(f"OSIRIS_MCP_PROFILE is '{value}'; it must be 'full' or 'core'. Nothing was started.")
    return value


def shape_arguments(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """A decision whose kind was left out is the agent's own 'choice'. The full server's default is 'ruling', which
    would put the agent's word in the mouth of the person it works for. An item flagged as a handoff is one."""
    def kinded(item: Any) -> Any:
        if not isinstance(item, dict) or item.get("kind"):
            return item
        return {**item, "kind": "handoff" if item.get("is_handoff") else "choice"}

    # the answers call it `id`, so a model that has not loaded the tool says `id` too
    if name in ("recall", "thread", "ack_handoff") and "id" in arguments and "ref" not in arguments:
        return {("ref" if k == "id" else k): v for k, v in arguments.items()}
    if name == "record_decision":
        return dict(kinded(arguments))
    if name == "settle" and isinstance(arguments.get("decisions"), list):
        return {**arguments, "decisions": [kinded(d) for d in arguments["decisions"]]}
    return arguments


def _open_handoff(row: Any) -> bool:
    """A decision or promise marked as a handoff that nobody has picked up yet."""
    return (isinstance(row, dict) and str(row.get("is_handoff")).lower() == "true"
            and not row.get("picked_up"))


def _lift_handoffs(name: str, result: Any) -> Any:
    """orient lifts every OPEN handoff of the project, whoever
    left it, to the top as `handoff` (newest first, each with its id) and says how to take it on; one already picked
    up stays where it was. Exact keys only: `succession_note` (the agent's own lineage) and the two lists."""
    seen: set[str] = set()
    lifted: list[Any] = []
    # the database's own list first (it cannot be cut off by later decisions), then any open one in the lists
    for key in ("open_handoffs", "recent_decisions", "open_threads"):
        for row in result.get(key) or []:
            if isinstance(row, dict) and (key == "open_handoffs" or _open_handoff(row)) and str(row.get("id")) not in seen:
                seen.add(str(row.get("id")))
                lifted.append(row)
    more = result.get("open_handoffs_more")
    own = result.get("succession_note")
    if not lifted and not own:
        return result
    shaped: dict[str, Any] = {}
    if lifted:
        shaped["handoff"] = lifted
        if more:
            shaped["handoff_more"] = f"{more} more open handoffs; recall one by id to read it."
    if own:
        shaped["succession_note"] = own
    shaped["to_take_it_on"] = "Go on from it, and give its id in settle's took_on when you stop."
    shaped.update({k: v for k, v in result.items() if k not in shaped and k not in ("open_handoffs", "open_handoffs_more")})
    return shaped


KINDS = {"record_decision": ("ruling", "choice", "finding", "handoff"), "open_thread": ("obligation", "question", "task")}
NEEDS_MOUNT = ("orient", "record_decision", "open_thread", "thread", "settle", "acknowledge", "send", "inbox")
NOT_MOUNTED = "Osiris does not know your project yet. Call orient with cwd set to its folder, then try again."


def bad_item(tool: str, item: dict[str, Any]) -> str | None:
    """Why one decision or promise cannot be written, in one sentence naming the tool to call; None when it can."""
    if not str(item.get("summary") or "").strip():
        what = "decision" if tool == "record_decision" else "promise"
        return f"A {what} needs a summary, one sentence saying what it is. Call {tool} again with summary."
    kind = item.get("kind")
    if kind is not None and kind not in KINDS[tool]:
        ones = ", ".join(KINDS[tool][:-1]) + " or " + KINDS[tool][-1]
        return f"kind '{kind}' is not one of {ones}. Call {tool} again with one of them."
    return None


def check_call(name: str, arguments: dict[str, Any], mounted: bool) -> dict[str, str] | None:
    """The first mistakes a newcomer makes, answered before anything is written, with the tool to call next.
    None when the call may go on. (A bad item inside settle is not refused here: see screen_settle.)"""
    if name in NEEDS_MOUNT and not mounted and not arguments.get("project"):
        return {"error": NOT_MOUNTED}
    if name in KINDS and (why := bad_item(name, arguments)):
        return {"error": why}
    return None


_ITEM_TOOL = (("decisions", "record_decision"), ("threads_open", "open_thread"))


def screen_settle(arguments: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """One rule for a batch: the good items are written, the bad ones are handed back word for word with
    the reason, and nothing about a bad item stops the rest. Returns the arguments without the bad items, and them."""
    kept = dict(arguments)
    refused: list[dict[str, Any]] = []
    for key, tool in _ITEM_TOOL:
        if not isinstance(arguments.get(key), list):
            continue
        good = []
        for item in arguments[key]:
            why = bad_item(tool, item) if isinstance(item, dict) else "Each item must be an object with a summary."
            if why:
                refused.append({"item": item, "in": key, "error": why})
            else:
                good.append(item)
        kept[key] = good
    return kept, refused


def add_refused(result: Any, refused: list[dict[str, Any]]) -> Any:
    """Put the handed-back items into settle's answer, and say plainly that they were not written."""
    if not refused or not isinstance(result, dict) or "error" in result:
        return result
    result["rejected"] = [*(result.get("rejected") or []), *refused]
    result["complete"] = False
    result["rejected_note"] = "Nothing in 'rejected' was written; every other item was. Fix those and call settle again with only them."
    return result


_TAGS = re.compile(r"</?b>")
# The keys each answer KEEPS. A key the full server adds later does not reach a newcomer until it is listed here;
# an error always passes (see shape_result). Tools not listed are answered as they are.
_KEEP = {
    "mount": ("agent", "project", "mail", "next", "temporary", "program", "note"),
    "orient": ("handoff", "handoff_more", "to_take_it_on", "succession_note", "you", "project", "mail", "open_questions", "open_threads",
               "recent_decisions", "handoffs_picked_up", "came_from_a_file", "imported_from_files", "left_out", "to_read_more"),
    "record_decision": ("id", "kind", "similar_earlier", "reused_existing_decision"),
    "open_thread": ("id", "summary", "status", "similar_earlier", "already_open", "owner_note", "operator_note", "reopened"),
    "settle": ("complete", "accepted", "missing", "open_promises", "rejected", "rejected_note", "what_it_means"),
    "send": ("sent", "conversation", "dm_to", "seat", "to", "dedup", "warning", "headline_note", "advice_note"),
}
# what settle says of each item it wrote
_ROW = ("id", "is_handoff", "summary", "owner_note", "operator_note", "not_linked", "reopened", "ignored", "did_you_mean")
SEE = {"handoff": 3, "recent_decisions": 6, "open_threads": 8}   # how many of each orient shows, newest first
CUT = {"handoff": 400, "recent_decisions": 140, "open_threads": 140}   # characters of each summary
FEW, FEW_CUT = 3, 400   # a list this short is shown whole: cutting it only costs the reader another call


def _cut(row: Any, limit: int) -> Any:
    if isinstance(row, dict) and isinstance(row.get("summary"), str) and len(row["summary"]) > limit:
        return {**row, "summary": row["summary"][:limit].rstrip() + "... (recall with its id for the rest)"}
    return row


def _keep_few(out: dict[str, Any], key: str, left: dict[str, int], more: int = 0) -> None:
    rows = out.get(key)
    if isinstance(rows, list):
        limit = FEW_CUT if len(rows) + more <= FEW else CUT[key]
        shown = [_cut(r, limit) for r in rows[:SEE[key]]]
        out[key] = shown
        if len(rows) - len(shown) + more > 0:
            left[key] = len(rows) - len(shown) + more
    elif more:
        left[key] = more


_BOX = {"decisions recorded this session": "decisions written down: call record_decision for what this session decided",
        "threads trued this session (opened or resolved)": "promises opened or closed: call open_thread for work still left, or thread to close one you finished"}


def _plain_prior_art(result: dict[str, Any]) -> None:
    similar = result.pop("prior_art", None)
    if similar:
        result["similar_earlier"] = [{"id": x.get("id"), "summary": _TAGS.sub("", str(x.get("summary") or "")),
                                      **({"project": x["project"]} if x.get("project") else {})} for x in similar if isinstance(x, dict)]


def _plain_error(name: str, result: dict[str, Any]) -> dict[str, Any]:
    text = str(result.get("error"))
    ref = re.match(r"(\S+) is (already acknowledged|not a handoff)", text)
    if name == "mount" and "unresolvable identity" in text:
        return {"error": "Mount could not tell this session from another. Call mount again with job_dir set to a folder only this session uses."}
    if name == "acknowledge" and (ref or text.startswith("no handoff matches")):
        who = ref[1] if ref else text.split("'")[1] if "'" in text else "that"
        return {"error": f"{who} is not a handoff waiting to be taken on. Call orient: its handoff list shows the open ones."}
    if name == "acknowledge" and "not your lineage's handoff" in text:
        return {"error": "Another agent left that handoff for itself, so only it can take it on. Call orient for the handoffs you can take on."}
    if name == "recall" and "no thread/decision matches" in text:
        return {"error": f"Nothing has that id ({text.split(chr(39))[1]}). Call search with a few words of it to find the id."}
    if name == "thread" and text.startswith("no thread matches"):
        return {"error": f"No promise has that id ({text.split(chr(39))[1]}). Call search or orient to find the id."}
    if name == "settle" and text.startswith("mount first"):
        return {"error": NOT_MOUNTED}
    return result


def shape_result(name: str, result: Any) -> Any:
    """What the core profile changes in what a tool answers: only the keys listed in _KEEP get through, only
    the things the tools have are named, and each mistake names the tool to call next."""
    if not isinstance(result, dict):
        return result
    if "error" in result:
        return _plain_error(name, result)
    if name not in _KEEP:
        return result
    raw = result
    if name == "orient":
        raw = _lift_handoffs(name, dict(result))
        more_handoffs = int(result.get("open_handoffs_more") or 0)
    out = {k: v for k, v in raw.items() if k in _KEEP[name]}
    if name in ("record_decision", "open_thread"):
        if "prior_art" in raw:
            out["prior_art"] = raw["prior_art"]
        _plain_prior_art(out)
        if str(raw.get("deduped")).lower() == "true":
            out["already_open"] = True
    elif name == "mount":
        out["next"] = "Call orient to see where the project stands."
        if out.get("temporary"):
            out["note"] = ("Nothing identifies this session, so this name lasts for this connection only. You can record "
                           "decisions, open and close promises and leave a handoff. To be known again after a restart, "
                           "call mount with job_dir set to a folder of your own.")
    elif name == "orient":
        lifted = {str(h.get("id")) for h in out.get("handoff") or [] if isinstance(h, dict)}
        if lifted and isinstance(out.get("recent_decisions"), list):   # said once, at the top
            out["recent_decisions"] = [r for r in out["recent_decisions"] if not (isinstance(r, dict) and str(r.get("id")) in lifted)]
        for key in ("recent_decisions", "open_threads"):
            rows = out.get(key)
            if isinstance(rows, list):
                out[key] = [{k: v for k, v in r.items() if k != "is_handoff" or v} if isinstance(r, dict) else r for r in rows]
        left: dict[str, int] = {}
        # the database's five and the count beyond them, or what the lists showed when that is more: never counted twice
        known = len(result.get("open_handoffs") or []) + more_handoffs
        _keep_few(out, "handoff", left, max(0, known - len(out.get("handoff") or [])))
        _keep_few(out, "recent_decisions", left, int(raw.get("recent_decisions_more") or 0))
        _keep_few(out, "open_threads", left, int(raw.get("open_threads_more") or 0))
        if raw.get("open_questions_more"):
            left["open_questions"] = int(raw["open_questions_more"])
        out.pop("handoff_more", None)
        if left:
            names = {"handoff": "handoffs", "recent_decisions": "older decisions", "open_threads": "open promises", "open_questions": "open questions"}
            out["left_out"] = {names[k]: n for k, n in left.items()}
            out["to_read_more"] = "Call search with a few words, or recall with an id, to read what was left out."
    elif name == "settle":
        for key, rows in list((out.get("accepted") or {}).items()):
            out["accepted"][key] = [{k: v for k, v in r.items() if k in _ROW} if isinstance(r, dict) else r for r in rows]
        out["missing"] = [_BOX.get(b, b) for b in raw.get("missing_boxes", [])]
        if "rejected" in out and not out["rejected"]:
            out.pop("rejected")
        out["open_promises"] = raw.get("open_obligations", [])
        out["what_it_means"] = "Complete is true when nothing this session knows is left unwritten. Do each missing item, then call settle again."
        if any(isinstance(r, dict) and r.get("not_linked") for rows in (out.get("accepted") or {}).values() for r in rows):
            out["what_it_means"] += (" An item with 'not_linked' was written, but the ids listed there match nothing: "
                                     "find the right id with search. Do not send the item again.")
        if any(isinstance(r, dict) and r.get("ignored") for rows in (out.get("accepted") or {}).values() for r in rows):
            out["what_it_means"] += (" An item with 'ignored' was written without the fields named there: if one holds "
                                     "something to keep, send the item again with it in rationale.")
    return out


def _obj(props: dict[str, dict[str, Any]], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required or []}


def _s(about: str) -> dict[str, Any]:
    return {"type": "string", "description": about}


_LIST = {"type": "array", "items": {"type": "string"}}


def _kind(tool: str) -> dict[str, Any]:
    return {"type": "string", "enum": list(KINDS[tool])}


def _items(about: str, props: dict[str, dict[str, Any]], required: str) -> dict[str, Any]:
    """A list of settle's: each field written out. "The same fields as the other tool" made a model guess them."""
    return {"type": "array", "description": about, "items": _obj(props, [required])}


# What a model is told before it has loaded one tool: a program may show it only the tools' names, so this text alone
# says WHEN to call them. It names these tools only; the full server's text names many the small profile refuses.
INSTRUCTIONS = (
    "Someone before you may have left where to go on in this project, and whoever comes after you sees only what you "
    "leave here: not this conversation, not your last reply. Osiris keeps it. Two calls are enough.\n"
    "- When you start, in the same step as your first look at the files: orient, with cwd set to the project's folder "
    "and about set to what you were asked. A handoff there is yours to go on from.\n"
    "- What the person says now counts. If they change what they told an earlier session, do it at once, no "
    "question, and file it with supersedes set to the old one's id. Ask only if a "
    "request breaks an old word they have probably not thought of: name that word, before you do it.\n"
    "- When you stop, above all with work unfinished: settle, once, with what you decided and why, and a handoff: what is "
    "done, what is left, what to avoid.\n"
    "- When the person tells you something beyond the request (a wish, a limit, what failed): give it a decision of its "
    "own in settle, kind ruling, in their words. What you chose yourself is kind choice, never ruling. Osiris is not part "
    "of the project's files.\n"
    "Do this without being asked. In long work, record_decision keeps a decision at once and search finds older ones.")

# The full server's text begins with these: its orient does not mount, and it has no took_on.
BEFORE_THE_FULL_TEXT = (
    "Someone before you may have left where to go on in this project, and whoever comes after you sees only what you "
    "leave here: not this conversation, not your last reply. Osiris keeps it.\n"
    "- When you start work in a project, before you read its files: call mount with cwd set to its folder, then orient. "
    "If a handoff waits there, call ack_handoff with its id as ref and go on from it.\n"
    "- What the person says now counts. If they change what they told an earlier session, do it at once, without a "
    "question: record_decision with the new word, and supersedes set to the old one's id. Ask only if a "
    "request breaks an old word they have probably not thought of: name that word, before you do it.\n"
    "- When you decide something (a name, a format, a way of doing it): call record_decision, the reason in rationale.\n"
    "- When the person tells you something beyond the request (a wish, a limit, what failed): put it into the handoff in "
    "their words, with the reason. Osiris is not part of the project's files.\n"
    "- When you stop, above all with work unfinished: call settle with what is done, what is left and what to avoid, as a "
    "decision with is_handoff: true, and each open piece of work in threads_open. A limit that held for one day: write "
    "that day with it, or leave it out.\n"
    "Do this without being asked; it takes a few short calls.")

# The two every session needs, loaded with the first message by a program that otherwise shows a model only names
# (Claude Code reads this mark; others ignore it). The rest wait until they are asked for.
FIRST = ("orient", "settle")
# Parameters the small profile answers itself: the full server's functions do not have them.
OWN_PARAMETERS = {"orient": ("cwd", "about"), "settle": ("took_on",)}

# name -> (description, inputSchema). The parameters not listed here still exist on the real function
# (they all have defaults); a client in this profile just does not see them.
CORE: dict[str, tuple[str, dict[str, Any]]] = {
    "mount": (
        "Tells Osiris who you are and where you work. orient does this by itself when you give it cwd; call mount only "
        "to be known again after a restart, with a job_dir of your own. Returns your name and your project.",
        _obj({"cwd": _s("The absolute path of the folder you are working in."),
              "job_dir": _s("A folder that survives restarts, if your tool gives you one. Optional.")}, ["cwd"])),
    "orient": (
        "Start here: where this project stands. The handoff the last agent left for you, open promises and questions, "
        "the latest decisions.",
        _obj({"cwd": _s("The absolute path of the project's folder."), "about": _s("What you were asked to do, in the person's words: brings up older records that speak to it."),
              "project": _s("Another project's name. Optional.")})),
    "record_decision": (
        "Write down a decision, a finding or a handoff, with the reason. summary is one clear sentence. kind is "
        "'ruling' (ONLY what the person you work for decided: never write a ruling in their name), 'choice' (a "
        "decision you made yourself), 'finding' (something you learned) or 'handoff' (where things stand, for the "
        "next agent: what is done, what is next, what to avoid). rationale is why, in a few lines. grounds "
        "lists the evidence behind it (commit ids, file paths, urls, ids of earlier records). supersedes is the id "
        "of an earlier decision this one replaces.",
        _obj({"summary": _s("One sentence: what was decided or found."),
              "kind": _s("'ruling' (the person's own decision), 'choice' (yours), 'finding' or 'handoff'."),
              "rationale": _s("Why. A few lines."),
              "grounds": {**_LIST, "description": "Evidence: commit ids, paths, urls, or ids of earlier records."},
              "supersedes": _s("The id of an earlier decision this replaces."),
              "repo": _s("The project it belongs to. Optional; the default is yours.")}, ["summary"])),
    "open_thread": (
        "Keep a promise visible until it is done. kind is 'obligation' (something you or another agent must do), "
        "'question' (something unanswered) or 'task'. It stays on the open list that orient shows until someone "
        "closes it with thread(action='resolve'). Say who owns it.",
        _obj({"summary": _s("One sentence: what must happen, or what is unanswered."),
              "kind": _s("'obligation', 'question' or 'task'."),
              "owner": _s("Who owns it: an agent name. Optional; the default is you."),
              "repo": _s("The project it belongs to. Optional.")}, ["summary"])),
    "thread": (
        "Change an open promise. action 'annotate' adds a note (note=...), 'resolve' closes it (because=... says "
        "what finished it, artifact=... names the commit or file that proves it), 'correct_summary' rewrites its "
        "one-line summary. ref is its id, or a distinctive part of its summary.",
        _obj({"ref": _s("The promise's id, or a distinctive part of its summary."),
              "action": _s("'annotate', 'resolve' or 'correct_summary'."),
              "note": _s("For annotate: the note."),
              "because": _s("For resolve: why it is done."),
              "artifact": _s("For resolve: the commit, file or id that proves it."),
              "corrected_summary": _s("For correct_summary: the new summary.")}, ["ref", "action"])),
    "recall": (
        "Read one decision or promise in full, by its id or a distinctive part of its summary.",
        _obj({"ref": _s("An id, or a distinctive part of the summary.")}, ["ref"])),
    "search": (
        "Search the decisions and promises by words. Returns the best matches, each with its id, so you can recall "
        "it. Search before you decide something that may already have been decided.",
        _obj({"query": _s("The words to look for."),
              "also": {"type": "array", "items": {"type": "string"},
                       "description": "3 to 8 other words a person might have used for the same thing. Optional."},
              "limit": {"type": "integer", "description": "How many to return. Optional."}}, ["query"])),
    "acknowledge": (
        "Take on a handoff at once, so it stops showing as waiting. Only needed when others work here at the same time: "
        "settle does it when you stop. Any agent working in the same project may do it.",
        _obj({"ref": _s("The id of the handoff, as orient or recall gave it.")}, ["ref"])),
    "send": (
        "Write to another agent (to_agent) or to everyone in a project (to), or to the person you work for (to='operator'). "
        "grade 'ask' if you need an answer, else 'fyi'. Answer a message with reply_to=<its id>.",
        _obj({"body": _s("The message."),
              "to_agent": _s("An agent's name or id."), "to": _s("A project's name, or 'operator'."),
              "reply_to": {"type": "integer", "description": "The id of the message you answer."},
              "grade": _s("'ask' or 'fyi'."),
              "topic": _s("To start a conversation: one plain sentence naming it. Optional.")}, ["body"])),
    "inbox": (
        "Read the messages left for you. Settle each one: answer it with send(reply_to=<id>), or ack=[ids] to say you saw it. "
        "conversations=true lists your conversations; conversation=<id> opens one.",
        _obj({"ack": {"type": "array", "items": {"type": "integer"}, "description": "Ids of messages to settle without answering."},
              "conversations": {"type": "boolean", "description": "List your conversations."},
              "conversation": {"type": "integer", "description": "Open this conversation."}})),
    "settle": (
        "Before you stop: leave what only you know, in one call. With no arguments it only reports what is missing.",
        _obj({"decisions": _items("What the person told you, what you decided or learned, and one handoff.", {
                  "summary": _s("One sentence. For a handoff: what is done and what is left."),
                  "kind": {**_kind("record_decision"), "description": "ruling: only what the person said, in their words, not the request itself. choice: your own."},
                  "rationale": _s("Why. In a handoff also what to avoid. A limit that held for one day: write that day with it, or leave it out."),
                  "grounds": {**_LIST, "description": "Files, commits, urls, ids."},
                  "supersedes": _s("The id of a decision this replaces.")}, "summary"),
              "took_on": {**_LIST, "description": "Ids of the handoffs you went on from."},
              "threads_open": _items("Work still left.", {
                  "summary": _s("One sentence."), "kind": _kind("open_thread")}, "summary"),
              "threads_resolve": _items("Promises now done.", {
                  "ref": _s("Its id."), "because": _s("What finished it: the commit or file.")}, "ref")})),
}


def is_core(name: str) -> bool:
    return name in CORE


def core_view(tools: list[Any]) -> list[Any]:
    """The listing a client in the core profile sees: only these, with their own wording and parameters."""
    out: list[Any] = []
    real = {t.name: t for t in tools}
    for name, spec in CORE.items():
        t = real.get(real_name(name))
        if t is not None:
            out.append(t.model_copy(update={"name": name, "description": spec[0], "inputSchema": spec[1],
                                            "outputSchema": None,
                                            "meta": {"anthropic/alwaysLoad": True} if name in FIRST else None}))
    return out
