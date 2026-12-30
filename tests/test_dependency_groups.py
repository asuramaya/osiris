# ruff: noqa: E501
"""The packages split into a small set and the `full` group stays true: what a small install runs
never imports a package of the group, the default stays the whole set, and the lock agrees."""
from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())
FULL = PYPROJECT["dependency-groups"]["full"]
# the import name of each package in the group
IMPORTS = {"arq": "arq", "redis": "redis", "playwright": "playwright", "keyring": "keyring",
           "reportlab": "reportlab", "phonenumbers": "phonenumbers", "model2vec": "model2vec",
           "python-igraph": "igraph", "scipy": "scipy", "fido2": "fido2", "zstandard": "zstandard"}


def _names(spec: str) -> str:
    return re.split(r"[<>=!~\[ ;]", spec, maxsplit=1)[0].lower()


def test_the_group_and_the_small_set_do_not_overlap_and_the_default_is_the_small_set() -> None:
    base = {_names(s) for s in PYPROJECT["project"]["dependencies"]}
    full = {_names(s) for s in FULL}
    assert full == set(IMPORTS) and not base & full
    # a bare `uv sync` is the small set plus the developer tools; the whole set is asked for by name
    assert PYPROJECT["tool"]["uv"]["default-groups"] == ["dev"]


def test_everything_that_runs_uv_for_the_whole_set_names_the_group() -> None:
    """A bare `uv sync` takes the packages of the `full` group away. Nothing that ships may run one
    where the whole set is needed: the deploy, the bring-up script, the snapshot, the image, the launcher."""
    must = {
        "deploy/up.sh": ["uv run --group full alembic", "uv run --group full uvicorn", "uv run --group full arq"],
        "scripts/update_deploy_snapshot.sh": ["uv sync --quiet --group full"],
        "Dockerfile": ["uv sync --frozen --no-dev --group full --no-install-project",
                       "RUN uv sync --frozen --no-dev --group full\n"],
        "osiris": ['flags="--group full"'],
        ".github/workflows/ci.yml": ["uv sync --locked --group full"],
    }
    for name, needles in must.items():
        text = (ROOT / name).read_text()
        for needle in needles:
            assert needle in text, f"{name} lacks {needle!r}"
    bare = re.compile(r"uv (?:sync|run)(?![^\n]*(?:--group full|--no-default-groups))")
    for path in [*(ROOT / "deploy").rglob("*.service"), *(ROOT / "deploy").rglob("*.sh"),
                 ROOT / "Dockerfile", ROOT / "osiris"]:
        for line in path.read_text().splitlines():
            if line.lstrip().startswith("#") or "$flags" in line:
                continue
            assert not bare.search(line), f"{path.name}: {line.strip()}"


def test_the_installer_names_the_group_for_a_worker_and_leaves_it_out_for_a_small_install() -> None:
    from src.installer import group_flags

    assert group_flags(True, "core") == ["--group", "full"]
    assert group_flags(False, "full") == ["--group", "full"]
    assert group_flags(False, "core") == ["--no-default-groups"]


def test_the_lock_agrees_with_the_project_file() -> None:
    got = subprocess.run(["uv", "lock", "--check", "--offline"], cwd=ROOT, capture_output=True,
                         text=True, timeout=120)
    assert got.returncode == 0, got.stderr[-400:]
    lock = (ROOT / "uv.lock").read_text()
    block = lock[lock.index('name = "osiris"\nversion'):]
    group = block[block.index("full = [\n"):block.index("]\n", block.index("full = [\n"))]
    assert all(f'name = "{n}"' in group for n in IMPORTS)


def test_what_setup_prints_of_a_migration_names_no_agent_no_quote_and_no_record_number() -> None:
    """A newcomer sees the first paragraph of each migration's docstring; it is plain words."""
    import ast

    bad = re.compile(r"Thoth|Khnum|Ptah|Seshat|Sekhmet|Imhotep|\bRa\b|DM \d|\bmsg\b|"
                     r"(?:thread|decision|ruling) [0-9a-f]{6}|task #\d+|\"[^\"]{25,}\"")
    found = []
    for path in sorted((ROOT / "alembic" / "versions").glob("[0-9]*.py")):
        doc = ast.get_docstring(ast.parse(path.read_text())) or ""
        for hit in bad.findall(doc.split("\n\n")[0]):
            found.append(f"{path.name}: {hit}")
    assert not found, found


def test_search_by_meaning_says_calmly_it_is_not_ready_and_which_command_gets_the_model(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    import asyncio
    import logging

    from src import missing
    from src.orchestrator import compositions, semantics
    from src.workers import arq_worker

    sentence = missing.meaning_not_ready()
    assert "not ready" in sentence and "setup --with-worker" in sentence
    # the model is not on the machine and cannot be fetched: the note says so
    embedder = semantics.Model2VecEmbedder("some/model")
    monkeypatch.setattr(semantics, "resolve_embedder", lambda: embedder)
    monkeypatch.setattr(semantics, "local_model_dir", lambda model: None)
    assert "not ready" in compositions._no_hits_note()
    # the worker: one plain line once, never the library's error
    def refuse(model: str) -> str:
        raise OSError("LocalEntryNotFoundError: cannot find the files in the local cache")

    monkeypatch.setattr(semantics, "fetch_model", refuse)
    monkeypatch.setattr(arq_worker, "_told_model_missing", False)
    from types import SimpleNamespace

    ctx = {"cascade": SimpleNamespace(actions=SimpleNamespace(pool=None))}
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            assert asyncio.run(arq_worker.embed_pass(ctx)) == 0  # unbounded-wait-ok: a stub
    said = [r.getMessage() for r in caplog.records if "not ready" in r.getMessage()]
    assert len(said) == 1 and "LocalEntryNotFound" not in caplog.text
