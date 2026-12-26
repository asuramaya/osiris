"""The packages split into a small set and the `full` group stays true: what a small install runs
never imports a package of the group, the default stays the whole set, and the lock agrees."""
from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYPROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())
FULL = PYPROJECT["dependency-groups"]["full"]
# the import name of each package in the group
IMPORTS = {"arq": "arq", "redis": "redis", "playwright": "playwright", "keyring": "keyring",
           "reportlab": "reportlab", "phonenumbers": "phonenumbers", "model2vec": "model2vec",
           "python-igraph": "igraph", "scipy": "scipy", "fido2": "fido2", "zstandard": "zstandard"}


def _names(spec: str) -> str:
    return re.split(r"[<>=!~\[ ;]", spec, maxsplit=1)[0].lower()


def test_the_group_and_the_small_set_do_not_overlap_and_the_default_is_everything() -> None:
    base = {_names(s) for s in PYPROJECT["project"]["dependencies"]}
    full = {_names(s) for s in FULL}
    assert full == set(IMPORTS) and not base & full
    assert set(PYPROJECT["tool"]["uv"]["default-groups"]) == {"full", "dev"}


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
