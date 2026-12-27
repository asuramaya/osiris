"""Every kind of line a conversation's record holds, and what the reader of the chat gets of it.

A record holds much that nobody said: counts, addresses, what the harness remembers for itself.
Leaving such a line out is right, but it must be decided, not happen: a kind that nobody looked at
once swallowed what agents said to each other. So each kind stands here with its fate:

  SHOWN     it is in the chat, as itself
  FOLDED    it is in the chat as an automatic message: one line with a title that opens
  LEFT_OUT  it is not in the chat, for the reason given

A kind that is not here is shown as one plain line that names it (`unknown`), never dropped. When
that line appears, look at what the kind holds and give it its place here.
"""
from __future__ import annotations

from typing import Any

SHOWN: dict[str, str] = {
    "user": "what was said to the agent, and what its steps gave back",
    "assistant": "what the agent said and did",
    "queue-operation": "a message sent while the agent worked, where it was sent",
    "attachment/queued_command": "the same message, as the agent got it; a notice is folded",
    "system/compact_boundary": "the agent's memory was condensed here",
    "system/local_command": "a command the harness answers by itself, and its answer",
    "system/away_summary": "the newest one, as the last line of the chat",
}
FOLDED: dict[str, str] = {
    "attachment/hook_blocking_error": "a hook held the agent back and told it why",
    "attachment/hook_non_blocking_error": "a hook failed",
    "attachment/hook_success": "what a hook told the agent; one that said nothing gives nothing",
    "attachment/hook_additional_context": "what a hook told the agent",
    "attachment/hook_system_message": "what a hook told the person",
    "attachment/plan_file_reference": "the plan the agent was given again",
    "attachment/session_cron_carry": "the timed tasks it took over",
    "system/api_error": "the connection to the model failed and was tried again",
    "system/informational": "what the harness told the person",
    "system/scheduled_task_fire": "a timed task began",
    "system/model_refusal_fallback": "another model went on",
}
_ITSELF = "what the harness keeps for itself; nobody said it"
_AGAIN = "the harness reminds the agent of its own rules; it is the same at every turn"
_TOOLS = "the list of what the agent can use"
_WHERE = "about the session: its place, its account, its address"
_MODE = "the mode stands at the message box"
LEFT_OUT: dict[str, str] = {
    **dict.fromkeys((
        "api-request", "api-request-blob", "api-request-route", "api-request-shape", "atis-latch",
        "call-started", "cost-state", "data-flow-records", "data-flow-incomplete", "derived-from",
        "file-history-snapshot", "file-history-delta", "fork-context-ref", "history-suppression",
        "last-prompt", "tools-used", "artifact-autoreact-ledger", "artifact-comment-monitor",
        "attachment/prompt_snapshot", "attachment/thinking_drop", "attachment/thinking_stripped",
        "attachment/inlined_image_paths"), _ITSELF),
    **dict.fromkeys((
        "ai-title", "agent-name", "custom-title", "summary", "bridge-session", "continued-in",
        "frame-link", "pr-link", "relocated", "session-owner", "worktree-state",
        "attachment/credential_org", "attachment/date", "attachment/date_change",
        "attachment/environment", "attachment/model", "attachment/remote_session_change",
        "attachment/session_context"), _WHERE),
    **dict.fromkeys((
        "mode", "permission-mode", "attachment/auto_mode", "attachment/auto_mode_exit",
        "attachment/plan_mode", "attachment/plan_mode_exit",
        "attachment/command_permissions"), _MODE),
    **dict.fromkeys((
        "attachment/total_tokens_reminder", "attachment/task_reminder",
        "attachment/silent_turn_reminder", "attachment/critical_system_reminder",
        "attachment/batching_reminder_sent", "attachment/bash_output_audience_note",
        "attachment/instructions"), _AGAIN),
    **dict.fromkeys((
        "attachment/deferred_tools_record", "attachment/deferred_tools_delta",
        "attachment/mcp_instructions_delta", "attachment/agent_listing_delta",
        "attachment/skill_listing", "attachment/invoked_skills",
        "attachment/skill_mention"), _TOOLS),
    "attachment/file": "a file named in a message; the message names it",
    "attachment/compact_file_reference": "files the agent had read, listed again for it",
    "attachment/edited_text_file": "a file changed; the change stands in its own step",
    "attachment/read_truncation_notice": "a read was cut; the step says how many lines it got",
    "attachment/task_status": "work in the background; it stands in the list of running work",
    "attachment/hook_cancelled": "a hook took too long; nothing was said",
    "attachment/hook_permission_decision": "the step it is about says whether it was allowed",
    "system/stop_hook_summary": "how long hooks took; what one said has a line of its own",
    "system/turn_duration": "how long a turn took; the steps say it",
}
# the parts of a message
BLOCKS: dict[str, tuple[str, str]] = {
    "text": ("shown", "words"), "image": ("shown", "a picture"),
    "tool_use": ("shown", "a step, a question, a message or a file"),
    "tool_result": ("shown", "what the step gave back"),
    "thinking": ("shown", "a quiet folded line, only where the transcript holds its words"),
    "redacted_thinking": ("left out", "sealed: nobody can read it, so no line is made"),
    "fallback": ("left out", "another model went on; that has a line of its own"),
    "tool_reference": ("left out", _TOOLS),
}


def name_of(obj: dict[str, Any]) -> str:
    """What a line is called here: its type, with the type of its attachment or its subtype."""
    kind = str(obj.get("type") or "")
    got = obj.get("attachment")
    under = got.get("type") if kind == "attachment" and isinstance(got, dict) else (
        obj.get("subtype") if kind == "system" else None)
    return f"{kind}/{under}" if under else kind


def _words(name: str, obj: dict[str, Any]) -> str:
    """What a folded line says."""
    got = obj.get("attachment")
    held: dict[str, Any] = got if isinstance(got, dict) else obj
    if name == "system/api_error":
        error = held.get("error")
        said = (error.get("formatted") or error.get("message")) if isinstance(error, dict) else ""
        return f"The connection to the model failed. {said or ''}".strip()
    if name == "attachment/session_cron_carry":
        tasks = held.get("tasks")
        said = "\n\n".join(str(t.get("prompt") or "") for t in tasks or [] if isinstance(t, dict))
        return f"Timed tasks taken over:\n{said}" if said else ""
    if name == "attachment/hook_blocking_error":
        if str(held.get("hookEvent") or "").endswith("Stop"):
            return ""                        # the same words come as a line of their own
        why = held.get("blockingError")
        return str(why.get("blockingError") or "") if isinstance(why, dict) else str(why or "")
    where = ("content", "planContent", "stderr", "prompt")
    said = next((held[k] for k in where if held.get(k)), "")
    if isinstance(said, list):
        said = "\n\n".join(str(s) for s in said if s)
    text = str(said or "").strip()
    if name == "system/scheduled_task_fire" and held.get("prompt"):
        text += "\n\n" + str(held["prompt"])
    return text


def unknown(name: str) -> str:
    return f"A line here is of a kind this page does not know yet: {name[:80]}."


def item(offset: int, obj: dict[str, Any]) -> list[dict[str, Any]]:
    """The item of a line that is no message: folded, the recap, a plain line for a kind nobody
    knows, or nothing where that was decided."""
    name = name_of(obj)
    if not name or name in LEFT_OUT:
        return []
    who, text = "plain", unknown(name)
    if name == "system/away_summary":
        who = "recap"
        text = str(obj.get("content") or "").replace("(disable recaps in /config)", "").strip()
    elif name in FOLDED:
        who, text = "note", _words(name, obj)
    elif name in SHOWN:
        return []
    return [{"id": f"{offset}.0", "at": obj.get("timestamp"), "who": who, "text": text,
             "tool": None}] if text else []


def once(items: list[dict[str, Any]], newest_page: bool) -> list[dict[str, Any]]:
    """A page's items with one plain line for each unknown kind, and of the recaps only the newest
    of the whole conversation."""
    seen: set[str] = set()
    out = []
    for it in reversed(items):
        if it["who"] in ("plain", "recap"):
            key = it["text"] if it["who"] == "plain" else "recap"
            if key in seen or (key == "recap" and not newest_page):
                continue
            seen.add(key)
        out.append(it)
    return out[::-1]
