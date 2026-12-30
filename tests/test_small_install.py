"""A small install leaves out the heavy packages (scipy, igraph, reportlab, phonenumbers, the
browser driver, the search model, compression, security keys). These tests keep that true.

HONESTY ABOUT HOW: uv cannot build a different environment offline here, so "the package is
absent" is simulated by a finder that makes `import scipy` raise ModuleNotFoundError exactly as
an absent package does, in a fresh process. The same blocker was also used by hand to really
start the memory server and the console (see the mail of the 630 MB job)."""
from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from src.missing import FULL_ONLY, MissingPackage, need
from src.orchestrator import graph_layout

ROOT = Path(__file__).resolve().parent.parent
BLOCKER = (
    "import sys, importlib.abc\n"
    "BLOCK = %r\n"
    "class B(importlib.abc.MetaPathFinder):\n"
    "    def find_spec(self, name, path, target=None):\n"
    "        if name.split('.')[0] in BLOCK:\n"
    "            raise ModuleNotFoundError(name, name=name.split('.')[0])\n"
    "sys.meta_path.insert(0, B())\n")


def _module_level_imports(tree: ast.Module) -> list[str]:
    """Every import that runs when the module is imported: not inside a function, a method or an
    `if TYPE_CHECKING:` block (those never run)."""
    found: list[str] = []

    def visit(nodes: list[ast.stmt]) -> None:
        for node in nodes:
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
                continue
            if isinstance(node, ast.If) and "TYPE_CHECKING" in ast.dump(node.test):
                visit(node.orelse)
                continue
            if isinstance(node, ast.Import):
                found.extend(a.name for a in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                found.append(node.module)
            for field in ("body", "orelse", "finalbody", "handlers"):
                inner = getattr(node, field, None)
                if isinstance(inner, list):
                    visit([n for n in inner if isinstance(n, ast.stmt)]
                          + [h for n in inner if isinstance(n, ast.ExceptHandler)
                             for h in n.body])

    visit(tree.body)
    return found


@pytest.mark.scans_whole_source
def test_no_module_imports_a_full_only_package_at_module_level() -> None:
    bad = []
    for path in (ROOT / "src").rglob("*.py"):
        for name in _module_level_imports(ast.parse(path.read_text())):
            if name.split(".")[0] in FULL_ONLY:
                bad.append(f"{path.relative_to(ROOT)}: {name}")
    assert not bad, f"a small install cannot import these at module level: {bad}"


def test_the_memory_server_the_console_setup_and_the_command_import_without_them() -> None:
    # redis and arq are in the full group too: only the worker and its helpers use them
    code = BLOCKER % ([*FULL_ONLY, "redis", "arq"],) + (
        "import src.mcp_server, src.api.app, src.installer, src.cli, src.installer_boot\n"
        "import src.orchestrator.graph_layout, src.orchestrator.graph_physics\n"
        "import src.orchestrator.semantics, src.connectors.registry, src.dissemination.brief\n"
        "print('imported')\n")
    got = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                         timeout=300)
    assert got.stdout.strip().endswith("imported"), got.stderr[-800:]


def test_a_missing_package_is_one_sentence_naming_the_command() -> None:
    with pytest.raises(MissingPackage) as exc:
        need("surely_not_installed_pkg", "Doing the thing")
    assert "`uv sync --group full`" in str(exc.value) and "\n" not in str(exc.value)


def test_the_numpy_pair_search_gives_the_same_pairs_as_the_kd_tree(
        monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("scipy")
    rng = np.random.default_rng(7)
    for n, r in ((50, 3.0), (400, 5.0), (1500, 2.0)):
        pos = rng.uniform(0, 100, size=(n, 2))
        anchors = rng.uniform(0, 100, size=(80, 2))
        with_scipy = {tuple(p) for p in graph_layout._close_pairs(pos, r).tolist()}
        anch = graph_layout._close_to_anchors(pos, anchors, r,
                                              graph_layout._anchor_tree(anchors))
        monkeypatch.setitem(sys.modules, "scipy.spatial", None)      # as if scipy were absent
        without = {tuple(p) for p in graph_layout._close_pairs(pos, r).tolist()}
        assert graph_layout._anchor_tree(anchors) is None
        anch2 = graph_layout._close_to_anchors(pos, anchors, r)
        monkeypatch.undo()
        assert with_scipy == without
        assert sorted(zip(*anch, strict=True)) == sorted(zip(*anch2, strict=True))


def test_a_blocked_scipy_still_declumps(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(sys.modules, "scipy.spatial", None)
    pos = np.array([[0.0, 0.0], [0.1, 0.0], [50.0, 50.0]])
    out = graph_layout._declump(pos, np.zeros((0, 2)), ["a", "b", "c"], min_sep=1.0)  # type: ignore[list-item]
    assert float(np.linalg.norm(out[0] - out[1])) >= 0.99


async def test_the_console_answers_a_missing_package_with_the_sentence() -> None:
    import json

    from src.api.app import create_app

    handler = create_app().exception_handlers[MissingPackage]
    got = await handler(None, MissingPackage("X needs the package y"))  # type: ignore[arg-type,misc]
    assert got.status_code == 501
    assert json.loads(got.body) == {"detail": "X needs the package y"}
