"""What each item of a conversation IS, decided once, here.

The page only draws these kinds; it never judges them. A reader of any harness's transcripts only
has to produce items ({who, text, tool, at}) and this gives each a kind:

  operator   what the operator wrote (never folded)
  condensed  the agent's memory was condensed here (what it held before and after; never folded)
  turn       nothing to show: a turn began with a message that stands earlier, where it was sent
  peer       what another agent said to this one, under its own name (its title always stands)
  sent       what the agent said to another (its title always stands)
  files      files the agent handed to the person, with its words about them (never folded)
  answer     the last words of a turn, after its last step (never folded)
  note       what an agent wrote while it worked, before its answer
  step       one thing it did (a tool call, with files and a test result when they are known)
  automatic  a notice of the system: hooks, finished background work, mail wakes
  recap      what the harness summed up while the person was away: the last line of the chat
  plain      a line of a kind nobody here knows, named (line_kinds.py)
  question   a question put to the operator (never folded)
  failure    something that stopped the work (never folded)

A turn is everything between two operator messages. Nothing is guessed: a step says it changed a
file only when it is a write, and says a test passed or failed only when its own output says so.
"""
from __future__ import annotations

import re
from typing import Any

KINDS = ("operator", "turn", "peer", "sent", "files", "condensed", "answer", "note",
         "step", "automatic", "recap", "plain", "question", "failure", "thought")
# a call that puts a question to the operator and waits for the answer
QUESTION_CALLS = {"AskUserQuestion", "ExitPlanMode"}
# calls that write a file: the one thing a stretch may truthfully say "changed"
WRITE_CALLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}
_TEST_RUNNER = re.compile(
    r"\b(pytest|py\.test|unittest|jest|vitest|mocha|cargo test|go test|npm (?:run )?test|"
    r"yarn test|pnpm test|node --test|make test)\b")
_PYTEST_SUMMARY = re.compile(r"=+ (?:(\d+) failed)?,? ?(?:(\d+) passed)?.* in [\d.]+s", re.I)
_COUNT = re.compile(r"(\d+) (passed|failed|errors?)\b", re.I)


def files_of(raw_name: str, args: Any) -> list[str]:
    """The file a write call changes, or nothing."""
    if raw_name in WRITE_CALLS and isinstance(args, dict):
        path = args.get("file_path") or args.get("notebook_path") or args.get("path")
        return [str(path)] if path else []
    return []


def run_outcome(command: str, ok: bool | None, output: str) -> dict[str, int] | None:
    """{passed, failed} when this was a test run and its own summary line says so; else None."""
    if ok is None or not _TEST_RUNNER.search(command or ""):
        return None
    tail = "\n".join(output.splitlines()[-12:])
    counts: dict[str, int] = {}
    for n, word in _COUNT.findall(tail):
        key = "passed" if word.lower() == "passed" else "failed"
        counts[key] = counts.get(key, 0) + int(n)
    if not counts and not _PYTEST_SUMMARY.search(tail):
        return None
    return {"passed": counts.get("passed", 0), "failed": counts.get("failed", 0)}


def classify(items: list[dict[str, Any]], continues: str | None = None) -> None:
    """Set `kind` on each item, in place. `continues` says what follows the last item in the same
    turn ("step" or "text"), None when the turn ends there or the transcript does."""
    turn: list[dict[str, Any]] = []

    def close(more: str | None) -> None:
        texts = [i for i in turn if i["kind"] == "text"]
        last_step = max((n for n, i in enumerate(turn) if i["kind"] in ("step", "question", "sent",
                                                                   "files")),
                        default=-1)
        for n, i in enumerate(turn):
            if i["kind"] != "text":
                continue
            final = i is texts[-1] and n > last_step and not more
            i["kind"] = "answer" if final else "note"

    for item in items:
        who, tool = item.get("who"), item.get("tool") or {}
        if who == "you":
            close(None)
            turn = []
            item["kind"] = "operator"
        elif who == "condense":
            item["kind"] = "condensed"
        elif who == "peer":
            close(None)
            turn = []
            item["kind"] = "peer"
        elif who == "note":
            item["kind"] = "automatic"
        elif who in ("recap", "plain", "thought"):
            item["kind"] = who
        elif item.get("failure"):
            item["kind"] = "failure"
        elif who == "tool":
            item["kind"] = item.get("out") or (
                "question" if tool.get("raw") in QUESTION_CALLS else "step")
        else:
            item["kind"] = "text"
        if item["kind"] not in ("operator", "peer", "condensed", "recap", "plain", "thought"):
            turn.append(item)
    close(continues)
