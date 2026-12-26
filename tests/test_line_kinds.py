# ruff: noqa: E501, E702
"""The guard over what a conversation shows: every kind of line and attachment we have seen is shown, folded with a title,
or left out for a reason that is written down; a kind nobody knows is shown as one plain line, never dropped in silence."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from src.orchestrator import conversation as conv
from src.orchestrator import line_kinds as lk
from src.orchestrator.step_view import call_view

from tests.test_calm_chat import _js, needs_node
from tests.test_sent_midway import WORK, _file, _queue, _row, _said, _stream, _t

# Every kind found in 660 records of this computer (2026-12-26), each with a line made after a real one.
ATT: dict[str, dict[str, Any]] = {
    "queued_command": {"prompt": "<task-notification><summary>The build is done</summary></task-notification>", "commandMode": "task-notification", "origin": {"kind": "task-notification"}},
    "hook_blocking_error": {"hookEvent": "PreToolUse", "blockingError": {"blockingError": "Write it down first."}}, "hook_non_blocking_error": {"stderr": "it broke"},
    "hook_success": {"content": "You are at home."}, "hook_additional_context": {"content": ["One.", "Two."]}, "hook_system_message": {"content": "1 request is waiting"},
    "plan_file_reference": {"planContent": "# The plan"}, "session_cron_carry": {"tasks": [{"prompt": "Read the mail."}]}}
SYS: dict[str, dict[str, Any]] = {
    "compact_boundary": {"compactMetadata": {"preTokens": 9, "postTokens": 1}}, "local_command": {"content": "<local-command-stdout>Set the model</local-command-stdout>"},
    "away_summary": {"content": "All is done. (disable recaps in /config)"}, "api_error": {"error": {"formatted": "Connection dropped"}}, "informational": {"content": "Disconnected"},
    "scheduled_task_fire": {"content": "Running scheduled task", "prompt": "Night loop"}, "model_refusal_fallback": {"content": "Went on with another model"}}
SEEN = {*(f"attachment/{k}" for k in (
    "agent_listing_delta auto_mode auto_mode_exit bash_output_audience_note batching_reminder_sent command_permissions compact_file_reference credential_org critical_system_reminder date date_change "
    "deferred_tools_delta deferred_tools_record edited_text_file environment file hook_additional_context hook_blocking_error hook_cancelled hook_non_blocking_error hook_permission_decision hook_success "
    "hook_system_message inlined_image_paths instructions invoked_skills mcp_instructions_delta model plan_file_reference plan_mode plan_mode_exit prompt_snapshot queued_command read_truncation_notice "
    "remote_session_change session_context session_cron_carry silent_turn_reminder skill_listing skill_mention task_reminder task_status thinking_drop thinking_stripped total_tokens_reminder").split()),
    *(f"system/{k}" for k in "api_error away_summary compact_boundary informational local_command model_refusal_fallback scheduled_task_fire stop_hook_summary turn_duration".split()),
    *("agent-name ai-title api-request api-request-blob api-request-route api-request-shape artifact-autoreact-ledger artifact-comment-monitor assistant atis-latch bridge-session call-started continued-in "
      "cost-state custom-title data-flow-incomplete data-flow-records derived-from file-history-delta file-history-snapshot fork-context-ref frame-link history-suppression last-prompt mode permission-mode "
      "pr-link queue-operation relocated session-owner tools-used user worktree-state").split()}


def _line(name: str, s: int) -> str:
    kind, _, under = name.partition("/")
    if name == "user":
        return _said("user", s, "a word", origin={"kind": "human"})
    if name == "assistant":
        return _said("assistant", s, [{"type": "text", "text": "an answer"}])
    if name == "queue-operation":
        return _queue("enqueue", s, "sent meanwhile")
    if kind == "attachment":
        return _row(parentUuid="p", type=kind, timestamp=_t(s), attachment={"type": under, "timestamp": _t(s), **ATT.get(under, {"content": "held"})})
    if kind == "system":
        return _row(parentUuid="p", type=kind, subtype=under, timestamp=_t(s), **SYS.get(under, {"content": "held"}))
    return _row(type=kind, timestamp=_t(s), content="held")


def test_every_kind_we_have_seen_has_exactly_one_fate_and_a_reason() -> None:
    fates = [lk.SHOWN, lk.FOLDED, lk.LEFT_OUT]
    known = [k for f in fates for k in f]
    assert len(known) == len(set(known)), "a kind stands in two lists"
    assert SEEN - set(known) == set(), "a kind we have seen has no fate"
    assert all(len(why) > 8 for f in fates for why in f.values())
    assert {n for n in SEEN if n in lk.FOLDED} == {f"attachment/{k}" for k in ATT if k != "queued_command"} | {
        "system/api_error", "system/informational", "system/scheduled_task_fire", "system/model_refusal_fallback"}


@pytest.mark.parametrize("name", sorted(SEEN))
def test_each_kind_gets_what_its_fate_says(tmp_path: Path, name: str) -> None:
    page = conv.read_page(_file(tmp_path, _line(name, 3)))["items"]
    if name in lk.LEFT_OUT:
        assert page == []
    elif name in lk.FOLDED or name == "attachment/queued_command":
        (it,) = page
        title = _js(f"return require('./said.js').saidNoteTitle({json.dumps(it['text'])});") if name == "attachment/queued_command" and needs_node.args[0] is False else it["text"]
        assert it["kind"] == "automatic" and title.strip()
    else:
        (it,) = page
        assert it["kind"] in ("operator", "answer", "condensed", "recap") and (it["text"] or it["kind"] == "condensed")


def test_a_whole_record_with_every_kind_loses_nothing_that_was_said(tmp_path: Path) -> None:
    f = _file(tmp_path, WORK, *(_line(n, 10 + k) for k, n in enumerate(sorted(SEEN))))
    kinds = [i["kind"] for i in conv.read_page(f, limit=200)["items"]]
    assert kinds.count("automatic") == len(lk.FOLDED) + 1 and kinds.count("recap") == 1 and kinds.count("condensed") == 1 and "plain" not in kinds


def test_a_kind_nobody_knows_is_one_plain_line(tmp_path: Path) -> None:
    f = _file(tmp_path, WORK, *[_row(type="attachment", timestamp=_t(9 + n), attachment={"type": "new_thing", "content": "x"}) for n in range(5)],
              _row(type="brand-new", timestamp=_t(20)), _row(type="system", subtype="odd", timestamp=_t(21)), _said("assistant", 22, [{"type": "hologram"}, {"type": "text", "text": "done"}]))
    items = conv.read_page(f)["items"]
    plain = [i["text"] for i in items if i["kind"] == "plain"]
    assert [next(n for n in ("attachment/new_thing", "brand-new", "system/odd", "assistant/hologram") if n in t) for t in plain] == ["attachment/new_thing", "brand-new", "system/odd", "assistant/hologram"]
    assert items[-1]["kind"] == "answer"
    if needs_node.args[0] is False:                 # live, the page names each once too
        live = _stream(f)
        kept = _js(f"return require('./said.js').saidKeep({json.dumps(live)}).filter(i=>i.kind==='plain').map(i=>i.text);")
        assert kept == plain


def test_unknown_lines_take_no_room_from_the_words_of_a_page(tmp_path: Path) -> None:
    f = _file(tmp_path, WORK, *[_row(type="brand-new", timestamp=_t(9), n=n) for n in range(50)])
    assert [i["kind"] for i in conv.read_page(f, limit=2)["items"]] == ["operator", "step", "plain"]


def test_the_parts_of_a_message_are_decided_too() -> None:
    assert all(fate in ("shown", "left out") and why for fate, why in lk.BLOCKS.values())
    assert call_view("Read", {"file_path": "/a"})["kind"] == "read"


def test_a_hook_that_said_nothing_gives_nothing(tmp_path: Path) -> None:
    f = _file(tmp_path, _row(type="attachment", timestamp=_t(1), attachment={"type": "hook_success", "content": "", "hookEvent": "PreToolUse"}))
    assert conv.read_page(f)["items"] == []


def test_what_held_the_agent_back_at_the_end_of_a_turn_is_told_once(tmp_path: Path) -> None:
    words = "Osiris: one message waits."
    f = _file(tmp_path, WORK, _said("user", 5, "Stop hook feedback:\n" + words, isMeta=True),
              _row(type="attachment", timestamp=_t(5), attachment={"type": "hook_blocking_error", "hookEvent": "Stop", "blockingError": {"blockingError": words}}))
    assert [i["kind"] for i in conv.read_page(f)["items"]] == ["operator", "step", "automatic"]


# ── the recap ───────────────────────────────────────────────────────────────
def _recap(s: int, text: str) -> str:
    return _row(parentUuid="p", type="system", subtype="away_summary", content=text + " (disable recaps in /config)", timestamp=_t(s))


def test_only_the_newest_recap_and_only_on_the_newest_page(tmp_path: Path) -> None:
    f = _file(tmp_path, WORK, _recap(5, "Older."), _said("assistant", 6, [{"type": "text", "text": "done"}]), _recap(9, "Newest."))
    items = conv.read_page(f)["items"]
    assert [i["text"] for i in items if i["kind"] == "recap"] == ["Newest."] and items[-2]["kind"] == "answer"
    end = f.stat().st_size
    assert not [i for i in conv.read_page(f, before=end)["items"] if i["kind"] == "recap"]


@needs_node
def test_it_is_the_last_quiet_line_until_somebody_says_more() -> None:
    got = _js("""const {saidRecapHtml:r}=require('./said.js'), i=(kind,text)=>({id:kind+text,kind,text,at:'2026-12-24T10:00:00Z',who:'agent',tool:null});
const l=[i('operator','a'),i('answer','b'),i('recap','old'),i('recap','All <done>.'),i('automatic','x')];
return {end:r(l), more:r(l.concat([i('operator','c')])), none:r([]), kinds:t.talkStretches(require('./said.js').saidKeep(l),false).map(g=>g.kind)};""")
    assert 'class="said-recap"' in got["end"] and "Recap: All &lt;done&gt;." in got["end"] and "old" not in got["end"]
    assert got["more"] == "" and got["none"] == "" and got["kinds"] == ["say", "say", "stretch"]


@needs_node
def test_an_automatic_message_says_what_it_is_about() -> None:
    got = _js("""const s=require('./said.js').saidNoteTitle; return [s('<task-notification>\\n<task-id>b1</task-id>\\n<summary>The build is done</summary>'), s('<system-reminder>\\nBe brief.'), s('')];""")
    assert got == ["The build is done", "Be brief.", ""]
