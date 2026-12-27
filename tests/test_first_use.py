"""The first person to open a page does not make the others wait while its code is loaded."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# a fresh process: here the other tests have loaded nearly everything already
_LATE = """
import ast, gc, importlib.util, json, sys
from src.api import app, first_use
app.create_app()
aside = gc.get_freeze_count()

def late(tree):
    for n in ast.walk(tree):
        if isinstance(n, ast.ImportFrom) and not n.level and n.module:
            yield n.module
            for a in n.names:
                yield n.module + "." + a.name
        elif isinstance(n, ast.Import):
            for a in n.names:
                yield a.name

def missing(names):
    return [m for m in names if m.startswith("src.") and m not in sys.modules
            and is_module(m)]

def is_module(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False

tree = ast.parse(open(app.__file__).read())
functions = {f.name: f for f in ast.walk(tree)
             if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))}

def with_helpers(f, seen):
    # what a page loads itself and through the functions of app.py that it calls
    seen.add(f.name)
    out = list(late(f))
    for n in ast.walk(f):
        name = getattr(n.func, "id", "") if isinstance(n, ast.Call) else ""
        if name in functions and name not in seen:
            out += with_helpers(functions[name], seen)
    return out

found, out = {}, {}
for f in ast.walk(tree):
    if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)):
        for d in f.decorator_list:
            if (isinstance(d, ast.Call) and getattr(d.func, "attr", "") == "get" and d.args
                    and isinstance(d.args[0], ast.Constant)):
                found[d.args[0].value] = with_helpers(f, set())
for address in first_use.ADDRESSES:
    out[address] = missing(found[address]) if address in found else ["no such address"]
print(json.dumps({"late": out, "some": sum(len(v) for v in found.values()),
                  "aside": aside}))
"""


def test_the_named_pages_load_nothing_of_ours_when_they_are_first_opened() -> None:
    done = subprocess.run([sys.executable, "-c", _LATE], cwd=ROOT, capture_output=True,
                          text=True, timeout=60, check=False)
    assert done.returncode == 0, done.stderr[-2000:]
    said = json.loads(done.stdout.splitlines()[-1])
    assert said["some"] > 50, "the reading found hardly any late import, so it proves nothing"
    assert {a: m for a, m in said["late"].items() if m} == {}
    assert said["aside"] > 50_000, "the start's code is gone through at every clean-up of memory"


def test_a_module_that_cannot_be_loaded_does_not_stop_the_start(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from src.api import first_use

    asked: list[str] = []

    def refuse(name: str) -> None:
        asked.append(name)
        raise ImportError(name)

    monkeypatch.setattr(first_use.importlib, "import_module", refuse)
    first_use.load()
    assert asked == list(first_use.MODULES)
