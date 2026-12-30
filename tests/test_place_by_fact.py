# ruff: noqa: E501
"""Old decisions and references are placed by what can be looked up in the repositories, never by what they seem to be about."""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from src.actions.core import Actions
from src.orchestrator import placing
from src.orchestrator.filing import projects_of

NOW = datetime.now(UTC)
LONG = "The roof of the shed is laid in rows from the eaves upwards, each slate over the joint of the two below it. "


def _git(repo: Path, *words: str) -> str:
    # the date is fixed, so the ids are the same at every run: a random one is all digits now and then, which is no fact
    env = {**os.environ, **{f"GIT_{w}_{k}": v for w in ("AUTHOR", "COMMITTER") for k, v in (("NAME", "t"), ("EMAIL", "t@example.com"), ("DATE", "2026-12-01T12:00:00Z"))}}
    return subprocess.run(["git", "-C", str(repo), *words], capture_output=True, text=True, check=True, timeout=30, env=env).stdout.strip()


def _repo(home: Path, name: str, **files: str) -> tuple[Path, str]:
    repo = home / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    return repo, _write(repo, **files)


def _write(repo: Path, **files: str) -> str:
    for f, text in files.items():
        (repo / f"{f}.md").write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", f"more of {repo.name}")
    return _git(repo, "rev-parse", "HEAD")


async def _thing(a: Actions, kind: str, key: str, source: str = "session", **props: Any) -> Any:
    oid = await a.create_or_find_object(kind, f"{kind.lower()}:{key}", source)
    for k, v in props.items():
        await a.assert_property(oid, k, v, source, NOW, 0.9, evidence_class="self_declared")
    return oid


@pytest.fixture
async def world(actions: Actions, tmp_path: Path) -> dict[str, Any]:
    a = actions
    shed, first = _repo(tmp_path, "shed", roof=f"# Roof\n\n{LONG * 3}\n", both=f"{LONG * 2} Nobody else.", keys=f"{LONG}The token is abc123, said once. {LONG}")
    second = _write(shed, roof="All new.")                      # the old words are only in the past now
    barn, third = _repo(tmp_path, "barn", hay=f"Hay is kept dry. {LONG * 2} Nobody else.")
    _loose, fourth = _repo(tmp_path, "beside", odd="Straw. " * 60)     # a repository that is no project
    ids = {}
    for name, folder in (("shed", shed), ("barn", barn)):
        ids[name] = await a.create_or_find_object("SoftwareProject", f"repo:{name}", "test")
        await a.assert_property(ids[name], "on_disk_path", str(folder), "test", NOW, 0.9, evidence_class="self_declared")
    before = NOW - timedelta(days=1)
    for who, where in (("agent:aaaa1111", "shed"), ("agent:bbbb1111", "barn")):
        await a.create_link(await a.create_or_find_object("Agent", who, "test"), ids[where], "works_in", "test", before, 0.9, evidence_class="self_declared")
    r, d = "Reference", "Decision"
    things = {
        "past": await _thing(a, r, "past", name="Roof", vendor="barn", body=f"Roof\n{LONG * 3}"),       # who read it in says nothing
        "twice": await _thing(a, r, "twice", name="Both", body=f"{LONG * 2}Nobody else."),
        "secret": await _thing(a, r, "secret", name="Keys", body=f"{LONG}The token is [REDACTED], said once. {LONG}"),
        "short": await _thing(a, r, "short", name="Short", body="Hay is kept dry."),
        "odd": await _thing(a, r, "odd", name="Odd", body="Straw. " * 60),
        "topic": await _thing(a, r, "topic", name="Topic", topic="barn-history", body=f"# Roof {LONG * 3}"),
        "agree": await _thing(a, d, "agree", "agent:aaaa1111", summary=f"Roof done in {first[:8]}", rationale=f"and {second}"),
        "against": await _thing(a, d, "against", "agent:bbbb1111", summary=f"Looked at {first[:8]}"),
        "alone": await _thing(a, d, "alone", summary=f"Hay in {third[:7]}, see also 20261230 and deadbee1"),
        "several": await _thing(a, d, "several", summary=f"{first[:8]} and {third[:8]}"),
        "elsewhere": await _thing(a, d, "elsewhere", summary=f"{first[:8]} and {fourth[:8]}"),
        "words": await _thing(a, d, "words", summary="The shed has a new roof"),
    }
    # any seven letters of a commit may by chance be a number or a word; then it is no fact
    return {"ids": ids, "things": things}


async def test_only_facts_that_agree_place_a_record_and_a_label_takes_it_back(actions: Actions, world: dict[str, Any]) -> None:
    pool, ids, things = actions.pool, world["ids"], world["things"]
    rows = {r["id"]: r for r in await placing.plan(pool)}
    got = {k: (rows[i]["project"], rows[i]["alone"]) for k, i in things.items()}
    assert got == {
        "past": ("shed", False), "secret": ("shed", False), "agree": ("shed", False), "alone": ("barn", True),
        **{k: (None, False) for k in ("twice", "short", "odd", "topic", "against", "several", "elsewhere", "words")}}
    why = {k: rows[i]["why"] for k, i in things.items()}
    assert "roof.md" in why["past"] and why["agree"].startswith("2 of the 2") and "barn, shed" in why["twice"]
    assert why["against"] == "facts disagree: shed, but its writer worked in barn" and "its topic says barn" in why["topic"]
    assert "beside" in why["odd"] and why["words"] == why["short"] == "no fact found"

    placed = {things[k] for k in ("past", "secret", "agree", "alone")}
    assert await projects_of(pool, list(things.values())) == {}
    assert await placing.carry_out(actions, list(rows.values()), "one") == 4
    assert (await projects_of(pool, list(things.values()))).keys() == placed
    assert await placing.carry_out(actions, list(rows.values()), "again") == 0          # an old plan places nothing twice
    await actions.create_link(things["past"], ids["barn"], "in_repo", "agent:aaaa1111", datetime.now(UTC), 0.9, evidence_class="self_declared")
    assert await placing.undo(actions, "other") == {"taken back": 0, "stay": 0}
    assert await placing.undo(actions, "one") == {"taken back": 4, "stay": 1}
    assert await projects_of(pool, list(things.values())) == {things["past"]: ids["barn"]}
    assert {r["id"] for r in await placing.plan(pool) if r["to"]} == placed - {things["past"]}      # and it can be done again


@pytest.mark.parametrize("words", [["list", "--apply"], ["undo"], ["undo", "--apply"]])
def test_the_script_writes_only_under_a_label(words: list[str]) -> None:
    root = Path(__file__).resolve().parents[1]
    done = subprocess.run([sys.executable, "scripts/place_by_fact.py", *words], cwd=root, capture_output=True, text=True, timeout=60,
                          env={**os.environ, "PYTHONPATH": str(root)}, check=False)
    assert done.returncode == 2 and "--label" in done.stderr
