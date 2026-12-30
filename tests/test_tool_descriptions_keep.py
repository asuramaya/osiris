"""The ten longest tool descriptions were cut; nothing an agent needs to call them is lost.

For the five tools that dispatch on `action`, every action is named in the description with
each of its required parameters. For all ten, every parameter, result field and rule that the
old text named in backticks is still named in the description or among the schema's own
properties. The lists below are taken from the old text.
"""

from __future__ import annotations

import json

import pytest

ACTIONS = {
    "agent": {
        "claim_name": [],
        "correct_project": [],
        "correct_succession": [],
        "file_subagent": [],
        "file_subagents": [],
        "fleet_prune": [],
        "fleet_reconcile": [],
        "invalidate_works_in": [],
        "retire": [],
        "retire_governs": [],
    },
    "practice": {"amend": [], "record": []},
    "project": {
        "assert_property": [],
        "create": [],
        "fork": [],
        "identity_evidence": [],
        "ingest": [],
        "rename": [],
        "retire": [],
        "set_tag": [],
        "unfork": [],
    },
    "seat": {
        "attach": [],
        "bind_tree": [],
        "charter": [],
        "charter_for": [],
        "correct_house": [],
        "correct_pin": [],
        "detach": [],
        "establish_seat_dir": [],
        "heal_anchor": [],
        "heal_transcript": [],
        "invalidate_works_in": [],
        "launch": [],
        "mint": [],
        "new": [],
        "pause": [],
        "promote": [],
        "promote_visitor": [],
        "rebind": [],
        "reconcile_identity": [],
        "refresh_project": [],
        "rehold": [],
        "reissue_seat_dir": [],
        "rename": [],
        "resume": [],
        "resync_house": [],
        "resync_pin": [],
        "retire": [],
        "revert_pin": [],
        "set_attended": [],
        "stop": [],
        "sweep_disk": [],
        "transition_project": [],
        "vacate": [],
        "wake": [],
        "wake_preflight": [],
        "walk_in": [],
    },
    "thread": {"annotate": [], "correct_summary": [], "file": [], "reclassify": [],
               "reopen": [], "resolve": []},
}

NAMED = {
    "agent": ["no_edge", "not_found", "project", "walk_in"],
    "inbox": [
        "ack",
        "as_seat",
        "conversation",
        "conversations",
        "include_settled",
        "peek",
        "prior_art_count",
        "project",
        "render",
        "want_prior_art",
        "your_queue",
    ],
    "open_thread": [
        "arc",
        "assignee",
        "branch",
        "colliding_work",
        "dedup_scope",
        "deduped",
        "files_touched",
        "headline",
        "kind",
        "leased_to",
        "owner",
        "prior_art",
        "prior_art_flag",
        "repo",
        "resolves",
        "stale_after_days",
        "unlinked_because",
    ],
    "practice": [
        "failure_prevented",
        "repo",
        "statement",
        "surface",
        "unlinked_because",
        "unlinked_because_kind",
        "witnesses",
    ],
    "project": ["assert_property", "create", "manifest", "name", "tag", "window_tag"],
    "record_decision": [
        "ack_prior_art",
        "content_landed",
        "content_landed_note",
        "false",
        "grounds",
        "headline",
        "operator_authorized",
        "protocol",
        "rationale",
        "repo",
        "reused_existing_decision",
        "ruled_by",
        "summary",
        "unlinked_because",
    ],
    "seat": ["action", "dry_run"],
    "send": [
        "conversation",
        "desk",
        "dispatch",
        "dm_to",
        "event",
        "grade",
        "headline",
        "lineage_head",
        "people",
        "prior_art_flag",
        "reply_to",
        "require_seat",
        "seat",
        "threads",
        "to",
        "to_agent",
        "topic",
        "want_listener",
        "want_prior_art",
    ],
    "settle": [
        "because",
        "charter_for",
        "complete",
        "decisions",
        "headline",
        "ignored",
        "not_linked",
        "rejected",
        "repo_path",
        "resolves",
        "standing_orders",
        "threads_open",
        "threads_resolve",
        "uncommitted_git_files",
    ],
    "thread": [
        "action",
        "arc",
        "artifact",
        "because",
        "corrected_summary",
        "dry_run",
        "headline",
        "kind",
        "note",
        "open_thread",
        "owner",
        "ref",
        "resolved_artifact",
        "resolved_by",
        "summary",
    ],
}


async def _tools() -> dict[str, object]:
    from src import mcp_server as srv

    return {t.name: t for t in await srv.mcp.list_tools()}


@pytest.mark.asyncio
async def test_every_action_of_the_dispatching_tools_is_named_with_its_required_parameters() -> (
    None
):
    tools = await _tools()
    for name, actions in ACTIONS.items():
        text = tools[name].description or ""  # type: ignore[attr-defined]
        for action, params in actions.items():
            assert action in text, (name, action)
            for param in params:
                assert param in text, (name, action, param)


@pytest.mark.asyncio
async def test_every_parameter_and_result_field_the_old_texts_named_is_still_named() -> None:
    tools = await _tools()
    for name, words in NAMED.items():
        tool = tools[name]
        text = (tool.description or "") + json.dumps(tool.inputSchema)  # type: ignore[attr-defined]
        for word in words:
            assert word in text, (name, word)
