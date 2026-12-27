"""The memory server is restarted (every deploy does it) and a program that gives
no session id stays who it was. Runs the real programs where they are installed, never in CI."""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))

import demo_handoff as demo  # noqa: E402
from handoff_stack import Stack, throwaway_stack  # noqa: E402
from scripted_model import Script, ScriptedModel  # noqa: E402

_INSTALLED = {kind: find() for kind, find in demo.FIND.items()}


def _decide(n: int) -> tuple[str, dict[str, str]]:
    return "record_decision", {"summary": f"Decision number {n}", "repo": demo.PROJECT}


def _through_a_restart(cwd: str, stack: Stack) -> Script:
    yield "mount", {"cwd": cwd}
    yield _decide(1)
    stack.restart_server()
    yield _decide(2)          # not a word about mounting: the program reconnects by itself
    yield "mount", {"cwd": cwd}
    yield _decide(3)
    return "done"


def _continued(cwd: str) -> Script:
    yield "mount", {"cwd": cwd}
    yield _decide(4)
    return "done"


@pytest.mark.parametrize("kind", sorted(_INSTALLED))
def test_it_keeps_its_identity_through_a_server_restart(
    kind: str, stack_dsn: str, redis_url: str,
) -> None:
    program = _INSTALLED[kind]
    if not program:
        pytest.skip(f"needs {kind} installed")
    _, name, configure, run = demo.OTHERS[kind]
    with throwaway_stack(dsn=stack_dsn, redis_url=redis_url) as stack:
        project = demo.new_project(stack)
        model = ScriptedModel(name)
        configure(stack, project, model)
        calls = []
        try:
            model.play(lambda: _through_a_restart(str(project), stack))
            run(stack, project, program)
            demo._check(model)
            calls += model.transcript
            stack.restart_server()
            model.play(lambda: _continued(str(project)))
            run(stack, project, program, "--continue")
            demo._check(model)
            calls += model.transcript
        finally:
            model.close()
        me = json.loads(calls[0][2])["agent"]
        wrote = []
        for tool, _, answer in calls:
            got = json.loads(answer)
            if tool == "mount":
                assert got["agent"] == me
            else:
                by = asyncio.run(demo.ask(stack.url, "recall", ref=got["id"]))["written_by"]
                wrote.append((by["agent"], by["harness"], by["model"]))
    assert wrote == [(me, kind, name)] * 4
