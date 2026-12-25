# ruff: noqa: E501
"""The small profile of the Osiris MCP server: nine tools, worded for a model new to Osiris.
Off by default (setting `osiris_mcp_profile`, env OSIRIS_MCP_PROFILE, "full" or "core").

It is a view, not a second server: the same functions answer, the same graph is written. The profile only
(1) lists these nine tools to a client, each with its own short description and only the parameters a
newcomer needs, and (2) refuses any other tool by name. With the setting at "full" nothing here runs.

The record types the nine tools cover: Project, Agent, Decision (kind ruling, finding or handoff), Promise
(an open thread: obligation, question or task) and Evidence (the `grounds` of a decision). Real use of the
whole server over a week, from `tool_traffic`, picked the nine: see the decision recorded with this change.
"""
from __future__ import annotations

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

    if name == "record_decision":
        return dict(kinded(arguments))
    if name == "settle" and isinstance(arguments.get("decisions"), list):
        return {**arguments, "decisions": [kinded(d) for d in arguments["decisions"]]}
    return arguments


def _open_handoff(row: Any) -> bool:
    """A decision or promise marked as a handoff that nobody has picked up yet."""
    return (isinstance(row, dict) and str(row.get("is_handoff")).lower() == "true"
            and not row.get("picked_up"))


def shape_result(name: str, result: Any) -> Any:
    """What the core profile changes in what a tool answers. orient lifts every OPEN handoff of the project, whoever
    left it, to the top as `handoff` (newest first, each with its id) and says how to take it on; one already picked
    up stays where it was. Exact keys only: `succession_note` (the agent's own lineage) and the two lists."""
    if name != "orient" or not isinstance(result, dict):
        return result
    seen: set[str] = set()
    lifted: list[Any] = []
    for key in ("recent_decisions", "open_threads"):
        for row in result.get(key) or []:
            if _open_handoff(row) and str(row.get("id")) not in seen:
                seen.add(str(row.get("id")))
                lifted.append(row)
    own = result.get("succession_note")
    if not lifted and not own:
        return result
    shaped: dict[str, Any] = {}
    if lifted:
        shaped["handoff"] = lifted
    if own:
        shaped["succession_note"] = own
    shaped["to_take_it_on"] = "Read the handoff, then call acknowledge with its id when you start the work."
    shaped.update({k: v for k, v in result.items() if k not in shaped})
    return shaped


def _obj(props: dict[str, dict[str, Any]], required: list[str] | None = None) -> dict[str, Any]:
    return {"type": "object", "properties": props, "required": required or []}


def _s(about: str) -> dict[str, Any]:
    return {"type": "string", "description": about}


_LIST = {"type": "array", "items": {"type": "string"}}
_ITEMS = {"type": "array", "items": {"type": "object"}}

# name -> (description, inputSchema). The parameters not listed here still exist on the real function
# (they all have defaults); a client in this profile just does not see them.
CORE: dict[str, tuple[str, dict[str, Any]]] = {
    "mount": (
        "Start here, once per session. Tells Osiris who you are and where you work, so everything you write "
        "is recorded as yours. cwd is the folder you are working in. Returns your name, your project and how "
        "many messages wait for you.",
        _obj({"cwd": _s("The absolute path of the folder you are working in."),
              "job_dir": _s("A folder that survives restarts, if your tool gives you one. Optional.")}, ["cwd"])),
    "orient": (
        "Where things stand right now: the promises still open, the latest decisions, and the handoff the last "
        "agent left for you. Call it after mount, and again whenever you lose the thread. A handoff stands first; when you take its work on, call acknowledge.",
        _obj({"project": _s("A project name. Optional; the default is yours.")})),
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
              "limit": {"type": "integer", "description": "How many to return. Optional."}}, ["query"])),
    "acknowledge": (
        "Pick up a handoff. After orient shows you the handoff the last agent left, call this with its id so it stops "
        "showing as waiting and is recorded as taken on by you. Any agent working in the same project may do it.",
        _obj({"ref": _s("The id of the handoff, as orient or recall gave it.")}, ["ref"])),
    "settle": (
        "Before you stop: write back everything that lives only in your head, in one call, and learn what is "
        "still missing. decisions and threads_open are lists of items with the same fields as record_decision and "
        "open_thread; threads_resolve is a list of items with the same fields as thread(action='resolve'). With no "
        "arguments it only reports. Mark a handoff with is_handoff: true on a decision.",
        _obj({"decisions": {**_ITEMS, "description": "Decisions to record, as record_decision arguments."},
              "threads_open": {**_ITEMS, "description": "Promises to open, as open_thread arguments."},
              "threads_resolve": {**_ITEMS, "description": "Promises to close, as thread arguments."}})),
}


def is_core(name: str) -> bool:
    return name in CORE


def core_view(tools: list[Any]) -> list[Any]:
    """The listing a client in the core profile sees: only the nine, with their own wording and parameters."""
    out: list[Any] = []
    real = {t.name: t for t in tools}
    for name, spec in CORE.items():
        t = real.get(real_name(name))
        if t is not None:
            out.append(t.model_copy(update={"name": name, "description": spec[0], "inputSchema": spec[1],
                                            "outputSchema": None}))
    return out
