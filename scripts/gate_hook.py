"""THE GATES-ARE-LAW MECHANISM (task #131 follow-up). Actions need mechanical state machines
and enforcement as a rule, because rules that are only documents nobody reads don't hold.
"Gates: TMPDIR=... pytest <touched> / ruff / mypy" has
been typed in every dispatch this house has ever sent and checked by nothing. A commit can
land fully ungated and no mechanism here would ever know. This is the mechanism, and its
acceptance test is not "tests pass": it is that the sentence
stops needing to be typed once it's armed.

TWO USES, ONE CODE PATH (never two implementations that can silently diverge):
  1. `git config core.hooksPath .githooks` + this script wired as `.githooks/pre-commit`
     (not done by this commit; installing it is a separate, deliberate act) runs it on the
     STAGED tree at commit time.
  2. `--audit A..B` re-derives the SAME check per-commit over a historical range, each
     commit in its own disposable `git worktree` (never the live shared tree; this repo has
     4 concurrent agents in it and a naive `git checkout <sha>` here would corrupt every one
     of their in-flight uncommitted edits). This is how the mechanism was PROVEN before being
     armed, not asserted.

REFUSE, NEVER ADVISE: a failing gate is a nonzero
exit. Git aborts the commit outright, the same shape as the deploy dirty-guard, never a
warning line a caller can choose to keep reading past. But armed is a SEPARATE bit from
BUILT: `Settings.osiris_gate_hook_enforce` (src/config/settings.py) must be True for a
failure to actually refuse, the exact same field-and-default shape used for
`osiris_closure_miner_enabled`, not a bespoke env var, to keep the pattern consistent.
Default False (the shipped state) still runs every check and
PRINTS what it found, so the mechanism is observable and auditable before it can wedge a
single live commit in a shared tree.

TOUCHED-FILES-ONLY BY CONSTRUCTION, not an afterthought: the full
suite measured 209s under real 4-agent concurrency, and a per-commit gate demanding that is
unshippable, since everyone disables it within a day. `resolve_test_files` is the base
resolution: exact basename match first (`src/x/y.py` <-> `tests/test_y.py`, ~59% of this
repo's modules), then `_file_references_module` walks the AST of every other `tests/` file
for a REAL import of the module (`from mod import ...`, bare `import mod`, or the
package-level `from <parent> import <leaf>` form) to catch the rest, never a text/regex
match against the file body, and never a full-suite fallback. Was a substring-plus-
word-boundary regex until an audit caught it producing a false match (a
module name that happened to appear as a bare word inside an unrelated prose string, not an
import, the same defect class as #104's "stop" matching the filename osiris_stophook.py).
`classify_test_files` then splits that set into
DIRECT (exercises the touched module's own logic, always runs, no cap) and FIXTURE-ONLY
(imports the module purely to seed a row for some OTHER module's test, subject to
`_PYTEST_FANOUT_CAP`), self-calibrated per touched module by which imported names are a
strict majority of the candidate set (from an empirical mounts.py split: 27 of
34 resolved files import ONLY `save_mount` and never call it as the function under test; 7
import something else and do). A hub-module touch is no longer zero coverage: only the
files that were never testing that module's own logic get skipped past the cap. A touched
file with truly no resolvable test (`__init__.py`, deploy config) correctly runs no
pytest at all. A file that is NOT a python module (a console page or style sheet under src/,
a data file, a script) is read by NAME: every test whose text names it runs
(`_tests_naming`), since no import could ever link them. ruff/mypy still gate it,
whole-project, because both are already fast enough
(single-digit seconds) to not need scoping. Every scoped pytest run passes `-n 4` explicitly
(`_PYTEST_XDIST_CAP`) rather than inheriting whatever `-n auto` default lands in
pyproject.toml, since this gate can fire from multiple concurrent agents' commits at once, and
a fixed small cap here bounds worst-case total worker count on a host measured with
swap already fully exhausted.

WHAT THIS CANNOT CATCH, named plainly, including what it CANNOT catch:
a test file that exercises a touched module WITHOUT importing it by that exact dotted path
(re-exported through an unrelated module, exercised only via an integration test that never
names the module directly) is invisible to both the grep tier and the DIRECT/FIXTURE-ONLY
split built on top of it, the same class of gap `resolve_test_files`'s own docstring names,
inherited rather than solved by `classify_test_files` (an honest caveat:
"N direct" is a verified FLOOR, never a ceiling). This is a real, bounded blind spot, not a
hidden one; `--audit`'s own report names it as a caveat, never as zero.

THE STAGE-RACE GUARD: A TOCTOU GUARD, NOT A #117 CURE.
One investigation into whether #117's shape 3 ("a status flag outliving the state it
described") is mechanizable found NO general path; this is not that. It is one narrow,
separately-motivated mechanism: prior documentation already recorded, in
prose, that a verify-then-commit check on a shared git index is a SNAPSHOT, not a
GUARANTEE, because the index is shared mutable state, so a concurrent agent's own `git add`
can land between your `git diff --staged` check and your `git commit`. Reproduced live
before this was built (throwaway repo, a pre-commit hook that sleeps 5s): a SECOND process's
`git add` during the FIRST process's hook execution lands, silently, INSIDE the first
commit; git does NOT hold the index lock across a hook's own run. This means gate_hook's own
gate execution (up to `_PYTEST_TIMEOUT_SECS`) is itself a live, previously-unrecognized
EXTENSION of exactly this race window, not merely a place that could report on it.

`cmd_precommit` now hashes the staged diff (`_staged_diff_digest`, full `git diff --cached`
text, not just names, since file-list alone would miss a same-file content race) BEFORE
calling `run_gates` and AGAIN immediately after. A mismatch means the tree the gates just
checked is not the tree about to be committed, reported as its own verdict word, RACE,
distinct from FAILED/TIMEOUT/SKIPPED/ok (never folded into "a gate failed," the exact
vocabulary-collapse shape #117 piece (a) exists to catch), and refused under the SAME
`osiris_gate_hook_enforce` flag as every other gate here, never a separate arming bit.

NAMED HONESTLY, NOT OVERSOLD: this closes the window WHILE gates run (proven real, and
probably the LARGER window in practice: up to 180s vs. a human/agent's near-instant
diff-then-commit pair). It does NOT close the window BEFORE `git commit` is even invoked:
the exact timing of the original incident this guards against, where the race landed between
the agent's manual `git diff --staged` review and their separate `git commit` call, before
this hook's process exists at all. Nothing running only after `git commit` starts can see
before that point. The prior warning therefore still stands for that narrower residual
case; its post-commit repair recipe (git reset --soft HEAD^ + selective unstage) becomes
unnecessary only for races this guard actually catches, not for the pre-invocation gap.

#117's SECOND RULE, A NUDGE NOT A GATE. Piece (a) of #117 (tests/test_receipt_vocabulary.py)
is the mechanical, automatable half: a behavioral test that a status vocabulary never
collapses "didn't happen" onto "happened cleanly" (the exact defect it was built to
catch). Piece (b), DERIVATION TRACE, is explicitly NOT automatable the same way. The
honest split: whether a receipt field is genuinely templated from a locally-computed variable
that was forced through the real branch/exception/return path, versus a string literal or a
raw `args.get()`/parameter echo standing in for a value that should have been resolved first,
is a judgment call, not a syntax check. So this prints a QUESTION, never a verdict, whenever a
STAGED diff adds or modifies a function with a receipt-shaped signature (`@mcp.tool()` or
`-> dict[str, Any]`), `receipt_shaped_touches` below, wired only into `cmd_precommit`'s
report (a retroactive `--audit` over already-merged history has no live author to hand the
question to). MECHANICAL TRIGGER ONLY: it fires on the SHAPE, never inspects whether the body
actually has the problem, same honest split as (a)/(b) generally, and it can never affect
`ok`/the exit code, by construction (the printed block carries no truth value to fold into
`_status_word`).
"""
from __future__ import annotations

import argparse
import ast
import contextlib
import hashlib
import os
import re
import subprocess
import sys
import textwrap
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from scripts.push_guard import git_common_dir

REPO_ROOT = Path(__file__).resolve().parent.parent


def _load_sibling(name: str) -> Any:
    """A module that sits beside this script, from THIS copy of the scripts folder. The hook
    runs the calling tree's own gate_hook.py with the main checkout's interpreter, where
    `scripts` may resolve to the main checkout's package: a plain import would then find an
    older folder that lacks the new file (or a different copy of it)."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        f"_gate_{name}", Path(__file__).resolve().with_name(f"{name}.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class _NoQueue:
    """Stands in for the turn queue when its file is not beside this script: the gates must never
    stop working because a helper is missing, so they run without taking turns, and say so."""

    waited = None
    ran_anyway = False

    def __init__(self, **_: Any) -> None:
        self._said = False

    def ensure(self) -> None:
        if not self._said:
            self._said = True
            print("gate_hook: scripts/gate_queue.py is missing, so this gate does not take "
                  "turns with the others", flush=True)

    def release(self) -> None:
        return None

    def line(self) -> None:
        return None


try:
    Turn = _load_sibling("gate_queue").Turn
except (OSError, ImportError, AssertionError):
    Turn = _NoQueue
# NOT `REPO_ROOT / ".venv" / "bin"`: when this module's own copy is a
# worktree's (a different tree than the interpreter running it -- worktrees have no
# materialized .venv, .gitignore excludes it), REPO_ROOT is the worktree but the live
# interpreter is still whichever venv actually launched this process. `sys.executable` names
# that unconditionally, so VENV_BIN stays correct whether __file__ lives in the main
# checkout (the plain CLI/--audit path) or in a worktree (the pre-commit hook path, which
# already resolves the interpreter from the main checkout's venv before exec'ing this file).
# DELIBERATELY NOT `.resolve()`d (caught live by the worktree acceptance test):
# this is a uv-managed venv, and `.venv/bin/python` is a symlink straight to the
# shared uv toolchain (`~/.local/share/uv/python/.../bin/python3.12`), not a copy -- fully
# resolving it walks straight past the venv boundary to a directory with no ruff/mypy/pytest
# at all. `sys.executable` is already the absolute `.venv/bin/python3` path as actually
# invoked (verified: CPython does not resolve it), which is exactly the sibling directory
# those tools live in.
VENV_BIN = Path(sys.executable).parent

# A hub module (mounts.py: 34-37 test files resolved, measured live -- the exact count shifts
# a little commit to commit) makes the grep tier degrade toward the exact 209s full-suite
# cost this mechanism exists to avoid. Applies ONLY to the FIXTURE-ONLY tier that
# `classify_test_files` splits out -- the DIRECT tier (files
# that actually exercise the touched module, 7 of mounts.py's 34) always runs regardless of
# this cap, so a hub-module touch no longer means zero coverage, only that files merely
# seeding a row for some OTHER module's test get skipped. SKIPPED is reported distinctly from
# PASSED, never treated as a failure.
_PYTEST_FANOUT_CAP = 12
# When the fixture-only tier is over the cap, running none of it left a hub-module touch
# with no coverage from the very files that exercise it indirectly. The first
# _PYTEST_FANOUT_CAP of them (sorted, so the choice is deterministic) now run in a second,
# separate pytest invocation under this budget. A failure there refuses the commit like any
# other; a run that does not finish inside the budget is not a failure, it is named as not
# run, exactly like the files past the cap. Never the full suite, and never part of the
# main run's own timeout, so it cannot turn a slow box into a refused commit.
_FIXTURE_ONLY_BUDGET_SECS = 90
_PYTEST_TIMEOUT_SECS = 180

# THE gate_hook CORRELATION GAP: a
# repo-wide static-scanner test (an AST/text walk over every file under src/ or tests/,
# checking a house-wide invariant rather than exercising one module's logic) never
# `import`s the specific module it might catch a regression in -- resolve_test_files'
# own import-based correlation can never associate ANY changed file with it, no matter
# what changed, so a regression one of these exists to catch can land past this gate
# entirely. LIVE SPECIMEN: a cli.py change (a new unmarked subprocess-shaped call,
# tests/test_unbounded_wait.py's own job to catch) shipped ungated because that file was
# never in the resolved set for a cli.py-only diff. Always included, unconditionally,
# regardless of what changed_files names -- correlation-proof by construction, since
# "the whole repo" is already the file set each one scans; disclosed in the receipt
# (`run_gates`'s own `always_included` note) rather than silently folded into the normal
# resolved set, so a reader can tell "ran because it was touched" from "ran because it
# always does." CHEAP by construction: five of the six are pure/sync with no DB fixture
# at all (measured: zero `actions: Actions`/`async def` in any of them); the sixth,
# test_actions.py, is mostly ordinary DB-backed Actions unit tests -- only its own
# single static-scan function (`test_static_check_only_two_sites_write_the_supersedes_
# column`) is the repo-wide scanner this belongs here for, so it's named by NODE ID, not
# by whole file, to avoid dragging in the other 25 tests' own DB fixture cost on every
# commit regardless of relevance.
#
# THE RATCHET LINTS, a second kind of the same thing: each pins a repo-wide count or
# surface that any tree can move without touching a module its test imports, so import
# correlation can never select it, and a commit that tripped one passed this hook and
# failed the full gate. Two full gates failed that way in one week (the taxonomy drift
# baseline on a stacked tree; a group of tests reading the real credential store).
# They run on every commit, never subject to the fan-out cap. Measured together at about
# 11 seconds of test time, which is why they are cheap enough to be unconditional.
_RATCHET_LINTS: frozenset[str] = frozenset({
    "tests/test_taxonomy_drift.py",
    "tests/test_product_voice.py",
    "tests/test_command_names.py",
    "tests/test_no_real_home_state.py",
    "tests/test_tool_contract_diet.py",
})
_ALWAYS_INCLUDED_STATIC_SCANNERS: frozenset[str] = frozenset({
    "tests/test_unbounded_wait.py",
    "tests/test_link_classes.py",
    "tests/test_render_hygiene.py",
    "tests/test_sql_hygiene.py",
    "tests/test_inbox_catalog.py",
    "tests/test_actions.py::test_static_check_only_two_sites_write_the_supersedes_column",
    # reads every module's SQL; a reader added to handoffs.py broke it and three gates missed it
    "tests/test_current_order.py::test_no_reader_picks_a_current_value_by_observed_at_alone",
    "tests/test_assert_property_one_write.py::test_no_code_reads_the_assert_property_audit_rows",
    "tests/test_plain_words.py",
}) | _RATCHET_LINTS

# THE MARKER: a test that reads the whole source tree can fail on any change, and import
# correlation never selects it. Instead of naming such tests here one by one (the list lagged:
# tests/test_session_lock_guard.py was never in it, and a fault it would have caught passed this
# check and was found afterwards), a test says so about itself: `@pytest.mark.scans_whole_source`
# on the test, or `pytestmark = pytest.mark.scans_whole_source` for the whole file. They are found
# here by reading the text of tests/ (no import, a few milliseconds), so a new scanner is
# included by writing the marker and nothing else. The names above stay for the ratchet lints.
_SCANS_MARK = "scans_whole_source"
_MARK_FILE = re.compile(r"^pytestmark\s*=.*\bscans_whole_source\b", re.M)
_MARK_TEST = re.compile(
    r"^@pytest\.mark\.scans_whole_source\b[^\n]*\n(?:[ \t]*@[^\n]*\n)*"
    r"(?:async\s+)?def\s+(test_\w+)", re.M)


def marked_scanners(repo_root: Path) -> frozenset[str]:
    """The tests under `repo_root/tests` that mark themselves `scans_whole_source`: a whole file
    as "tests/test_x.py", a single test as "tests/test_x.py::test_name"."""
    found: set[str] = set()
    for path in sorted((repo_root / "tests").glob("test_*.py")):
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if _SCANS_MARK not in text:
            continue
        rel = f"tests/{path.name}"
        if _MARK_FILE.search(text):
            found.add(rel)
        else:
            found.update(f"{rel}::{name}" for name in _MARK_TEST.findall(text))
    return frozenset(found)


# THE INSTRUMENT FIX (after three consecutive TIMED-OUT-TWICE
# refusals on a genuinely clean commit under a measured 1-minute load of 15-32): a FIXED
# 180s twice measures the box, not the code, once the host is under real multi-agent
# contention (five concurrent seats can each fire this gate on the same shared tree,
# _PYTEST_XDIST_CAP's own docstring above). Scaling the timeout with the live 1-minute
# load average (`os.getloadavg()[0]`, POSIX-only, degrades to the fixed base on a
# platform without it, never crashes the gate over an instrumentation nicety) keeps the
# SAME two-strikes discipline (one retry, then refuse) while giving a genuinely
# overloaded host the wall-clock a lightly loaded one already gets by default. Below
# the established retry-authorization threshold (8, the same number set for
# "safe to retry a failed commit") the timeout is untouched; above it, scales linearly,
# capped at 4x base. A hang is still a hang eventually, this is tolerance, not
# blindness, the same rule the retry-once mechanism already holds one layer up.
_PYTEST_LOAD_THRESHOLD = 8.0
_PYTEST_TIMEOUT_MAX_SCALE = 4.0

# THE SECOND FACTOR: load alone still let the cap
# lie about a HEALTHY run. A scoped set of ~90 touched-adjacent files genuinely runs
# ~205s, measured live twice (once inside a failed gate_hook attempt, once standalone,
# both clean, zero failures) with load nowhere near _PYTEST_LOAD_THRESHOLD. The per-test
# pytest-timeout ceiling and conftest.py's own session watchdog (THE DEADLOCK FIX,
# pyproject.toml/tests/conftest.py) already bound a TRUE hang independently of this cap,
# so this cap's only remaining job is to stop refusing a commit whose tests were always
# going to finish, never to catch a hang itself (that job already moved elsewhere).
# Below this many scoped files the file-count factor is untouched (1.0x, same shape the
# load factor already has below ITS OWN threshold): an ordinary single-feature commit
# (single digits to low teens of touched-adjacent files, every commit this whole session)
# stays on the unscaled 180s baseline.
_PYTEST_FILES_THRESHOLD = 40
_PYTEST_FILES_MAX_SCALE = 2.5
# THE OUTER BOUND (unchanged in spirit): the fleet's own hand-run convention already
# treats a bare shell `timeout 1500` as the last resort for a FULL untruncated suite run,
# so this gate's own scoped-and-scaled cap must never exceed what the house
# already accepts as the outer ceiling for a run far larger than any gate_hook scope.
_PYTEST_TIMEOUT_ABSOLUTE_CAP = 1500


def _load_scaled_pytest_timeout(
    n_files: int, base: int = _PYTEST_TIMEOUT_SECS,
) -> tuple[int, float | None, float]:
    """(scaled_timeout_secs, load1, files_scale): TWO independent scale factors,
    combined multiplicatively then capped at `_PYTEST_TIMEOUT_ABSOLUTE_CAP`: live
    ambient load (`load1`, None when `os.getloadavg` is unavailable, never POSIX-
    guaranteed, in which case that factor is inert, 1.0) and the scoped file-set's own
    size (`files_scale`, always a real float; file count is always knowable, no
    platform gap the way load has). The caller names both in its own receipt so a
    scaled timeout is never silently indistinguishable from the fixed default, and a
    reader can tell WHICH factor (or both) actually moved the number."""
    try:
        load1: float | None = os.getloadavg()[0]
    except (OSError, AttributeError):
        load1 = None
    load_scale = (1.0 if load1 is None or load1 <= _PYTEST_LOAD_THRESHOLD
                 else min(load1 / _PYTEST_LOAD_THRESHOLD, _PYTEST_TIMEOUT_MAX_SCALE))
    files_scale = (1.0 if n_files <= _PYTEST_FILES_THRESHOLD
                   else min(n_files / _PYTEST_FILES_THRESHOLD, _PYTEST_FILES_MAX_SCALE))
    scaled = int(base * load_scale * files_scale)
    return min(scaled, _PYTEST_TIMEOUT_ABSOLUTE_CAP), load1, files_scale

# pytest's own "no tests were collected" exit status (pytest.ExitCode.NO_TESTS_COLLECTED).
# NOT a failure -- see the branch that consumes it for the incident that proved it.
_PYTEST_EXIT_NO_TESTS_COLLECTED = 5

# The omitted-files summary is always the FIRST line of a SKIPPED
# detail (see run_gates above): printing a fixed char cap keeps one pathological hub-module
# fan-out from producing an unreadable wall of text, but the cap must never look like the
# whole list ("could not show" must never render as "nothing to
# show"); see `_print_skip_detail` below.
_SKIP_SUMMARY_DISPLAY_CAP = 2000

# A #112 measurement: this box's swap was FULLY
# EXHAUSTED (8.0/8.0Gi) with 49 claude processes live at the time of the snapshot. `-n auto`
# spawns one worker per core (20 here), and this gate can fire from MULTIPLE concurrent
# agents' commits at once (shared tree, up to ~5 seats), which multiplies exactly the
# contention that already had swap maxed out, not just this one invocation's own cost. The
# recommendation from that measurement was "4 to 8 as a starting cap, not measured against
# real concurrent multi-agent load," leaving this gate to pick the exact number, since this is
# the thing that runs it on every commit. Picked the conservative end of that range: 4 workers
# x up to ~5 concurrent agents caps worst-case total workers near today's single-run `-n auto`
# number, on a host that was already out of swap running less than that.
_PYTEST_XDIST_CAP = 8
# The cap was 4 when this box had 8 GB and swap was full. It has 61 GB now, a worker takes 0.2 to
# 0.7 GB, and most of the slow tests wait (a test file of 203 s used 25 s of processor), so on a
# computer with room more workers finish sooner: four test files alone, 162 s at 4 workers and
# 106 s at 8. With room taken (two gates at once, other programs) more workers only add
# contention: two gates together took 153 s on average at 4 and 154 s at 8 (three runs each, load
# 19 to 25, once 32), so the number follows the 1-minute load: all 8 while the load is under the
# number of cores, 6 up to 1.5 times the cores, 4 (what it was) beyond.
_PYTEST_XDIST_BUSY = 6
_PYTEST_XDIST_FLOOR = 4
_PYTEST_BUSY_LOAD_PER_CORE = 1.5


def _xdist_workers() -> int:
    """How many pytest workers this run takes, from the 1-minute load now (unknown load takes
    the cap)."""
    try:
        load1 = os.getloadavg()[0]
    except (OSError, AttributeError):
        return _PYTEST_XDIST_CAP
    cores = os.cpu_count() or 1
    if load1 < cores:
        return _PYTEST_XDIST_CAP
    if load1 <= _PYTEST_BUSY_LOAD_PER_CORE * cores:
        return _PYTEST_XDIST_BUSY
    return _PYTEST_XDIST_FLOOR


def _module_path(src_file: str) -> str | None:
    """`src/orchestrator/smoke.py` -> `src.orchestrator.smoke`; None for non-`src/` files
    (scripts/, tests/ themselves need no reverse lookup: a touched test file just runs)."""
    if not src_file.startswith("src/") or not src_file.endswith(".py"):
        return None
    return src_file[:-3].replace("/", ".")


def _file_references_module(test_file: Path, mod: str) -> bool:
    """True iff this test file has a REAL import of `mod`: `from mod import ...`, bare
    `import mod` (aliased or not), or the package-level form `from <parent of mod> import
    <leaf of mod>`. AST-based, never a text/regex match against the whole file body: a bare
    word inside a string literal or comment is not an import (the
    test_mailbox.py false match: it imported an unrelated name from the SAME PACKAGE and
    separately contained the bare word "smoke" only in a prose string, and the old
    substring-plus-word-boundary heuristic conflated the two into a false signal, the same
    defect class as #104's "stop" matching the filename osiris_stophook.py). Walks the WHOLE
    file, not just top-level statements, matching `_module_imports`'s own reach."""
    try:
        tree = ast.parse(test_file.read_text())
    except (OSError, SyntaxError):
        return False
    parent_mod, _, leaf = mod.rpartition(".")
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == mod:
                return True
            if parent_mod and node.module == parent_mod and any(
                alias.name == leaf for alias in node.names
            ):
                return True
        elif isinstance(node, ast.Import) and any(
            alias.name == mod for alias in node.names
        ):
            return True
    return False


_NAMED_SUFFIXES = (".js", ".css", ".html", ".json", ".md", ".sql", ".sh", ".toml", ".yml", ".yaml")


def _is_read_by_name(path: str) -> bool:
    """A changed file the tests can only know by its name: anything under src/ that is not python
    (the console's pages and styles, data files) and the scripts/ folder."""
    if path.startswith("tests/"):
        return False
    under_src = path.startswith("src/") and path.endswith(_NAMED_SUFFIXES)
    return under_src or path.startswith("scripts/")


_NAME_CACHE: dict[str, str] = {}


def _tests_naming(path: str, all_test_files: list[str], repo_root: Path) -> set[str]:
    """Every test file whose text names `path`'s file: the bare file name standing on its own (not
    inside a longer name: `console.js` is not `check_console.js`), so `(_STATIC / "console.js")`,
    `"/ui/console.js"` and `'src/ui/static/console.js'` all count."""
    name = Path(path).name
    pattern = re.compile(r"(?<![\w.-])" + re.escape(name) + r"(?![\w-])")
    hit: set[str] = set()
    for tf in all_test_files:
        key = f"{repo_root}:{tf}"
        text = _NAME_CACHE.get(key)
        if text is None:
            try:
                text = (repo_root / tf).read_text()
            except OSError:
                text = ""
            _NAME_CACHE[key] = text
        if pattern.search(text):
            hit.add(tf)
    return hit


def resolve_test_files(changed_files: list[str], repo_root: Path = REPO_ROOT) -> set[str]:
    """Changed repo-relative paths -> the test files worth running for them. See the module
    docstring's "TOUCHED-FILES-ONLY" paragraph for the two-tier resolution and its named
    blind spot. Pure except for the AST tier's read of the tests/ tree: no git, no
    subprocess with a nonzero-exit surface, fully unit-testable with a tmp_path tree."""
    tests_dir = repo_root / "tests"
    all_test_files = sorted(
        str(p.relative_to(repo_root)) for p in tests_dir.glob("test_*.py")
    ) if tests_dir.is_dir() else []

    out: set[str] = set()
    for f in changed_files:
        if f.startswith("tests/") and f.endswith(".py"):
            out.add(f)
            continue
        mod = _module_path(f)
        if mod is None:
            # a file that is not a python module of src/ (a script, a page, a style sheet, a json
            # file) is read BY NAME: every test that names it runs. Twice a change to space.js or
            # console.js passed the hook while the tests that read those files were red: only
            # python imports were followed.
            if _is_read_by_name(f):
                out.update(_tests_naming(f, all_test_files, repo_root))
            # the whole page is walked in a browser by one file; any part can break a path
            # (the Mail number's two sources went unseen: the test names no file it loads)
            if f.startswith("src/ui/static/") and f.endswith((".js", ".html", ".css")):
                out.update({"tests/test_navigation_ui.py"} & set(all_test_files))
            continue
        stem = Path(f).stem
        by_basename = f"tests/test_{stem}.py"
        if by_basename in all_test_files:
            out.add(by_basename)
        for tf in all_test_files:
            if tf in out:
                continue
            if _file_references_module(repo_root / tf, mod):
                out.add(tf)
    return out


def _module_imports(test_file: Path, mod: str) -> set[str]:
    """Every name this test file imports FROM `mod` specifically (`from mod import a, b as
    c` -> `{"a", "b"}`, the ORIGINAL name not the local alias): walks the WHOLE file, not
    just top-level statements, since real examples import inside function bodies (`from src
    import mcp_server as srv` inside a test function). Empty set
    if the file doesn't import from `mod` at all, or can't be parsed."""
    try:
        tree = ast.parse(test_file.read_text())
    except (OSError, SyntaxError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == mod:
            names.update(alias.name for alias in node.names)
    return names


# THE CONSOLE'S PAGES: a test that opens the console in a browser serves every file under
# src/ui/static, usually through a helper of another test file, so no import ever ties it to
# overview.js or globalpage.js, and a change there broke tests/test_search_none.py while the check
# neither ran it nor named it. Every test file that uses the browser fixture (`chromium_available`)
# therefore joins the run when anything under src/ui/static changed. They count as fixture-only,
# so past the fan-out cap the rest are named in the receipt as not run, never dropped silently.
_UI_TREE = "src/ui/static/"
_BROWSER_FIXTURE = "chromium_available"


def browser_tests(repo_root: Path) -> frozenset[str]:
    """The test files under `repo_root/tests` that open the console in a browser."""
    found: set[str] = set()
    for path in sorted((repo_root / "tests").glob("test_*.py")):
        try:
            if _BROWSER_FIXTURE in path.read_text(encoding="utf-8"):
                found.add(f"tests/{path.name}")
        except (OSError, UnicodeDecodeError):
            continue
    return frozenset(found)


def classify_test_files(
    changed_files: list[str], repo_root: Path = REPO_ROOT,
) -> tuple[set[str], set[str]]:
    """(direct, fixture_only): DIRECT files exercise a touched module's own logic and must
    always run regardless of the fan-out cap; FIXTURE-ONLY files import that module purely to
    seed test data for something else (from an empirical finding on mounts.py:
    27 of 34 resolved files import ONLY `save_mount`, never call it as the function under
    test; 7 import something else and DO exercise real logic). SELF-CALIBRATING per touched
    module, no hardcoded per-module allow-list: a name imported by a STRICT MAJORITY of a
    module's own candidate files is treated as a common/fixture name; a file importing
    anything outside that common set is DIRECT. Reproduces the manual mounts.py split
    without a table anyone has to maintain by hand.

    SAME BLIND SPOT AS `resolve_test_files`, inherited rather than solved (an honest
    caveat): a file that exercises the touched module only INDIRECTLY (calls a
    function that itself calls the touched module, never imports it by name) reads as
    fixture-only or invisible here exactly as it does there: "N direct" is a verified FLOOR,
    never a ceiling."""
    direct: set[str] = set()
    fixture_only: set[str] = set()
    for f in changed_files:
        if f.startswith("tests/") and f.endswith(".py"):
            direct.add(f)
            continue
        mod = _module_path(f)
        if mod is None:
            # a page, a style sheet, a script: its readers are found by name and all are direct
            # (they were found above and then dropped here, so none of them ever ran)
            direct |= resolve_test_files([f], repo_root)
            continue
        candidates = resolve_test_files([f], repo_root)
        if not candidates:
            continue
        per_file_names = {tf: _module_imports(repo_root / tf, mod) for tf in candidates}
        if len(per_file_names) <= 1:
            # "common" is meaningless with nothing to be common RELATIVE TO -- a lone
            # candidate trivially satisfies any majority threshold against itself, which
            # would wrongly label the only test touching this module as fixture-only.
            direct.update(per_file_names)
            continue
        counts: dict[str, int] = {}
        for names in per_file_names.values():
            for n in names:
                counts[n] = counts.get(n, 0) + 1
        n_files = len(per_file_names)
        common = {n for n, c in counts.items() if c * 2 > n_files}
        # THE MODULE'S OWN TEST IS NEVER FIXTURE-ONLY: tests/test_<stem>.py is the file
        # written to exercise this module, whatever names it happens to import. In a hub
        # module most files import the same few names, so the own-test file can import only
        # those and read as "common" by majority; it was being omitted past the cap while
        # unrelated files that merely seed a row for it ran.
        own = f"tests/test_{Path(f).stem}.py"
        for tf, names in per_file_names.items():
            if tf != own and names and names <= common:
                fixture_only.add(tf)
            else:
                direct.add(tf)
    if any(f.startswith(_UI_TREE) for f in changed_files):
        fixture_only |= browser_tests(repo_root)
    fixture_only -= direct
    return direct, fixture_only


def _run(cmd: list[str], cwd: Path) -> tuple[bool, str]:
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    ok = proc.returncode == 0
    out = (proc.stdout or "") + (proc.stderr or "")
    return ok, out.strip()


_RATCHET_TEST_NODEID = (
    "tests/test_tool_contract_diet.py::test_tool_contract_stays_under_the_ceiling"
)



_SAFE_TMPDIR = "/var/tmp/osiris-scratch"


def _tmpdir_nested_under_jobs_or_sessions(tmpdir: str) -> bool:
    """Same "jobs"/"sessions" path-component check `src/ingest/sessions.py`'s `_job_id`
    already uses to find a harness's own id in a job_dir, reused here for the opposite
    question: does THIS path itself sit inside one of those trees, rather than naming a
    throwaway location of its own."""
    parts = Path(tmpdir).parts
    return "jobs" in parts or "sessions" in parts


def _pytest_env(
    ambient: Mapping[str, str], extra: dict[str, str],
) -> tuple[dict[str, str], str | None]:
    """The gate's pytest subprocess env, with git's per-hook variables REMOVED, and TMPDIR
    guarded against sitting inside a live jobs/sessions tree. Returns `(env, note)`; `note`
    is None unless a relocation happened, and the caller must print it unconditionally
    (never silently absorbed into a per-check status word) so a defensive correction is
    always visible, not just inferred from an otherwise-unremarkable "ok".

    THE JOBS-TREE INCIDENT: a gate run whose TMPDIR sits under any
    `~/.claude/jobs/<id>` (or `.../sessions/<id>`) tree makes job-anchor tests read the
    RUNNER's own job id instead of a synthetic test one. Measured live,
    test_spawned_wake_carries_a_durable_job_dir_anchor returned a real running session's
    id before a narrower fix (`_job_id` taking the innermost
    component). That fix closed ONE symptom; the class remains open: a gate literally
    measuring the box it runs on, rather than a disposable location of its own. This call
    site already hardcodes a safe default (`_SAFE_TMPDIR`) so the gap has never fired in
    practice, but nothing enforced that structurally: a future edit to the call site, or
    ANY other caller of this function that supplies its own `extra`, could silently
    reintroduce it. RELOCATES rather than refuses: a defensive correction the gate can
    make and announce beats failing the whole commit over an environment variable it can
    fix itself.

    See the block comment at the pytest spawn site for the GIT_* incident this also
    exists for. Short version: git exports GIT_DIR/GIT_INDEX_FILE (absolute) into hooks it
    runs from a linked worktree, GIT_DIR overrides repository discovery for every
    descendant process, and `git -C <dir>` does NOT rescope it -- so correctly-written
    test fixtures operating on their own throwaway repos silently operate on the real
    shared one instead.

    Removes the GIT_* keys outright rather than blanking them: an EMPTY GIT_DIR is not
    "unset", it is a git directory whose path is the empty string, which fails
    differently and just as wrongly.
    """
    out = {k: v for k, v in ambient.items() if not k.startswith("GIT_")}
    out.update(extra)
    note = None
    tmpdir = out.get("TMPDIR")
    if tmpdir and _tmpdir_nested_under_jobs_or_sessions(tmpdir):
        note = (f"TMPDIR-RELOCATED: {tmpdir!r} sits under a jobs/sessions tree "
                f"(obligation 13d3ddbf — a gate run must never measure the box it runs "
                f"on) — relocated to {_SAFE_TMPDIR!r} for this pytest invocation.")
        out["TMPDIR"] = _SAFE_TMPDIR
    return out, note


def _is_merge_context(repo_root: Path) -> bool:
    """True for the commit-about-to-land in TWO cases: (1) live pre-commit, mid `git merge`,
    where `MERGE_HEAD` exists from the moment a merge starts conflict-free until the merge
    commit itself lands, the standard git signal for "this commit, once made, will have 2+
    parents"; (2) `--audit`'s retroactive replay, where the commit already exists at HEAD in
    its own disposable worktree, so read its actual parent count instead. Scoped this narrow
    on purpose: a NON-merge commit that happens to exceed the ratchet
    ceiling is a real, ordinary regression and must still refuse. This only recognizes the
    one named pattern where the growth landed via a merge whose own follow-up "ratchet:"
    commit (this house's established practice) has not landed yet."""
    ok, out = _run(["git", "rev-parse", "--verify", "-q", "MERGE_HEAD"], repo_root)
    if ok and out.strip():
        return True
    ok, out = _run(["git", "rev-list", "--parents", "-n", "1", "HEAD"], repo_root)
    if not ok or not out.strip():
        return False
    return len(out.split()) > 2  # HEAD's own sha + >=2 parent shas


def _pytest_sole_failure_is_ratchet_ceiling(out: str) -> bool:
    """True iff pytest's own `-q` "FAILED <nodeid> - ..." lines name EXACTLY the ratchet
    ceiling test and nothing else. Never a blanket exemption for merge commits generally:
    a merge that ALSO breaks something else (#133's own real specimens)
    must still refuse; only this one named, narrow failure shape is eligible."""
    failed = [line for line in out.splitlines() if line.startswith("FAILED ")]
    if len(failed) != 1:
        return False
    return failed[0].split(" ", 2)[1] == _RATCHET_TEST_NODEID


def _module_level_import_names(tree: ast.Module) -> set[str]:
    """Every name this module binds via a TOP-LEVEL `import`/`from ... import`: the
    population a function-local import can shadow. Never a nested import (those belong to
    their own scope, not the module's)."""
    names: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            names.update(alias.asname or alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(alias.asname or alias.name for alias in node.names)
    return names


def _own_scope_local_imports(
    func: ast.FunctionDef | ast.AsyncFunctionDef,
) -> list[tuple[str, int]]:
    """(name, lineno) for every name bound by an `import`/`from ... import` DIRECTLY in
    this function's own scope: walks the whole body (through if/for/while/try/with) but
    does NOT descend into a nested def/class/lambda, which each own a separate scope with
    its own local imports. Python's scoping rule (the actual mechanism behind the bug this
    lint exists to catch): any assignment anywhere in a function's body, at any nesting
    depth of a non-scope-creating block, makes that name local to the WHOLE function,
    not merely from that line onward."""
    out: list[tuple[str, int]] = []

    def walk(node: ast.AST) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                                   ast.ClassDef, ast.Lambda)):
                continue  # a separate scope: its own local imports are its own business
            if isinstance(child, ast.Import):
                out.extend(
                    (alias.asname or alias.name.split(".")[0], child.lineno)
                    for alias in child.names)
            elif isinstance(child, ast.ImportFrom):
                out.extend(
                    (alias.asname or alias.name, child.lineno) for alias in child.names)
            else:
                walk(child)

    walk(func)
    return out


def _reads_name_before(func: ast.AST, name: str, before_lineno: int) -> bool:
    """True iff `name` is READ (`ast.Name` in `Load` context) anywhere in `func`, INCLUDING
    nested def/lambda bodies, since those close over this scope by Python's own LEGB rule,
    at a line strictly before `before_lineno`. This is the execution-order discriminator:
    a shadow that is never read before its own import line is harmless
    (the common case, 18 of 19 candidates in the fleet-wide audit that motivated this);
    a shadow that IS read first, usually from a nested function called earlier in the same
    body, is a live NameError/UnboundLocalError waiting for that code path to run, the
    exact shape mailbox.py's send_message shipped with (a nested `_stamp_threads` closure,
    called before a redundant local `from datetime import ...` a few lines later)."""
    for node in ast.walk(func):
        if (isinstance(node, ast.Name) and node.id == name
                and isinstance(node.ctx, ast.Load) and node.lineno < before_lineno):
            return True
    return False


def shadow_before_use_violations(repo_root: Path, changed_files: list[str]) -> dict[str, list[str]]:
    """{file: [\"funcname shadows NAME at line N, read earlier at line M\", ...]} for every
    STAGED/touched `.py` file where a function-local import shadows a module-level import
    of the SAME name, AND that name is read somewhere in the function (including a nested
    closure) before the local import's own line: the ONE narrow, execution-order-based
    shape this check asks for, never the mere presence of a shadow (which the
    fleet-wide audit measured at 19 candidates, 18 harmless, this being the one real bug).
    TOUCHED-FILES-ONLY, same rule as `resolve_test_files`: a cheap, pure AST walk, no
    subprocess, no full-project cost. A file that fails to parse is skipped, never crashes
    the gate over it (ruff already gates syntax)."""
    out: dict[str, list[str]] = {}
    for f in changed_files:
        if not f.endswith(".py"):
            continue
        path = repo_root / f
        if not path.is_file():
            continue
        try:
            tree = ast.parse(path.read_text())
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        module_names = _module_level_import_names(tree)
        if not module_names:
            continue
        findings: list[str] = []
        for func in ast.walk(tree):
            if not isinstance(func, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            for name, lineno in _own_scope_local_imports(func):
                if name not in module_names:
                    continue
                if _reads_name_before(func, name, lineno):
                    findings.append(
                        f"{func.name} shadows {name!r} with a local import at line "
                        f"{lineno}: {name!r} is read earlier in the same function "
                        f"(module level already imports it; delete the local import)")
        if findings:
            out[f] = findings
    return out


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
def _junit_path(repo_root: Path, label: str) -> Path:
    """Where a pytest run's junit file is kept: one per worktree and batch (the main run and
    the fixture-only batch), beside each other, overwritten by the next run of that worktree."""
    folder = Path.home() / ".osiris" / "gate-reports"
    with contextlib.suppress(OSError):
        folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{repo_root.name}-{label}.xml"


def failed_tests_digest(junit: Path, label: str) -> str:
    """The tests that failed or broke in one run, each with the first line of what it said, read
    from the junit file (never from the summary line, which only counts). Empty when the file is
    missing or holds none."""
    import xml.etree.ElementTree as ET

    try:
        root = ET.parse(junit).getroot()
    except (OSError, ET.ParseError):
        return ""
    lines: list[str] = []
    for case in root.iter("testcase"):
        for kind in ("failure", "error"):
            bad = case.find(kind)
            if bad is None:
                continue
            said = (bad.get("message") or bad.text or "").strip().splitlines()
            first = next((x.strip() for x in said if x.strip()), "")
            name = f"{case.get('classname', '').replace('.', '/')}.py::{case.get('name', '')}"
            lines.append(f"  {name}: {first[:200]}")
    if not lines:
        return ""
    return f"FAILED TESTS, {label} ({len(lines)}); the whole file is {junit}:\n" + "\n".join(lines)


def _fixture_only_budget() -> int:
    """`_FIXTURE_ONLY_BUDGET_SECS` scaled by live load the way the main run's timeout is
    (same threshold, same cap), so a busy box does not make the batch pointless. The file
    count never scales it: the batch is always at most `_PYTEST_FANOUT_CAP` files."""
    return _load_scaled_pytest_timeout(0, _FIXTURE_ONLY_BUDGET_SECS)[0]


def _run_fixture_only_batch(
    files: list[str], repo_root: Path, budget: int = _FIXTURE_ONLY_BUDGET_SECS,
) -> tuple[str, str]:
    """The budgeted second run: `files` in one pytest invocation capped at `budget`
    seconds (`_fixture_only_budget()`, the base scaled by load). Returns ("passed" |
    "failed" | "timeout", output); a run that collected nothing counts as passed (a file
    with no tests is not a failure)."""
    pytest_env, _ = _pytest_env(
        os.environ, {"TMPDIR": _SAFE_TMPDIR, "OSIRIS_GATE_IN_TURN": "1"})
    try:
        proc = subprocess.run(
            [str(VENV_BIN / "pytest"), *files, "-q", "-p", "no:cacheprovider",
             f"--junitxml={_junit_path(repo_root, 'batch')}",
             "-n", str(_xdist_workers())], cwd=repo_root, capture_output=True, text=True,
            check=False, env=pytest_env, timeout=budget)
    except subprocess.TimeoutExpired:
        return "timeout", ""
    out = ((proc.stdout or "") + (proc.stderr or "")).strip()
    if proc.returncode in (0, _PYTEST_EXIT_NO_TESTS_COLLECTED):
        return "passed", out
    return "failed", out


_PYTEST_SUMMARY_RE = re.compile(
    r"\b(?:\d+ (?:passed|failed|errors?|skipped|xfailed|xpassed|deselected|rerun)"
    r"|no tests ran)\b")


def pytest_summary_line(out: str) -> str | None:
    """pytest's own closing line (`3 failed, 253 passed, 5 warnings in 30.1s`), or None when
    the output has none (a crash before collection, a kill, an empty capture). Read from the
    end, since it is the last thing pytest prints. This repo's pytest colours its output even
    when piped, so the escape codes are stripped first: left in, one sits between the digits
    and whatever precedes them and a word-boundary match finds nothing."""
    for line in reversed(_ANSI_RE.sub("", out).splitlines()):
        text = line.strip().strip("=").strip()
        if " in " in text and _PYTEST_SUMMARY_RE.search(text):
            return text
    return None


def run_gates(
    repo_root: Path, changed_files: list[str], info: dict[str, Any] | None = None,
    turn: Turn | None = None,
) -> dict[str, tuple[bool, str]]:
    """The gates, with the test runs taking turns on this computer (scripts/gate_queue.py): ruff
    and mypy run at once, and only a gate that is ready for its tests waits for a slot. A
    simple mistake in ruff or mypy is told without waiting and the tests are not queued for a
    commit that is refused anyway. The wait is not part of the tests' time limits. `turn`
    is for tests with a fake lock.

    See `_run_gates` for what each gate reports."""
    if info is None:
        info = {}
    turn = turn or Turn(who=f"the gate of {repo_root.name}")
    try:
        return _run_gates(repo_root, changed_files, info, turn)
    finally:
        turn.release()
        wait = turn.line()
        if wait:
            info["queue_line"] = wait
            info["queue_wait_secs"] = turn.waited
            print(wait, flush=True)


def _run_gates(
    repo_root: Path, changed_files: list[str], info: dict[str, Any], turn: Turn,
) -> dict[str, tuple[bool, str]]:
    """`info`, when given, is filled with the structured facts the report prints on every
    run so a pass is never a bare word: `files_run`, `omitted_files`, `omitted_reason`,
    `always_included`, `rc` (pytest's exit code, or "timeout", or None if it never ran)
    and `summary` (pytest's own closing line, or None).

    ruff/mypy stay whole-project (already single-digit seconds, no scoping needed);
    pytest is the one gate that must be scoped, or it re-imports the 209s full-suite cost
    this mechanism exists to avoid. `classify_test_files` splits the resolved set into DIRECT
    (always run, no cap) and FIXTURE-ONLY (subject to `_PYTEST_FANOUT_CAP`): a hub-module
    touch no longer means zero coverage, only that the files merely seeding a row for some
    OTHER module's test get skipped past the cap.

    A GATE THAT CANNOT DISTINGUISH "PASSED" FROM "NOT RUN" IS A DOCUMENT THAT COMPILES.
    This was the sharpest finding of the night, found INSIDE this tool, not by it:
    the first two retroactive audits reported "17/18 pass" as a real measurement when the
    flat fan-out cap was silently skipping pytest entirely for hub-module-heavy commits and
    the skip path returned `ok=True`, indistinguishable from a genuine pass. Every message
    that names an omission (over-cap fixture-only files skipped, whether alongside a real run
    of the direct tier or with nothing running at all) starts with the literal word "SKIPPED",
    and `_status_word` renders that as its own word, never folded into "ok". `ok` itself STAYS
    True for a skip (the enforcement semantics are unchanged and correct: an omitted file is
    ruff/mypy's job, not a reason to refuse an otherwise-clean commit); only the REPORTING
    is fixed, because a caller reading "ok" as "verified" was the actual defect, not the
    cap's own cost-saving choice to omit low-signal files. Neither tier resolving anything
    AND nothing omitted -> `(True, "no resolvable test files touched")`, the one case that
    is honestly a plain, unqualified "ok": there was nothing to skip in the first place."""
    results: dict[str, tuple[bool, str]] = {}
    info.update(files_run=[], omitted_files=[], omitted_reason="", always_included=[],
                rc=None, summary=None)
    results["ruff"] = _run(
        [str(VENV_BIN / "ruff"), "check", "src", "tests", "scripts"], repo_root)
    results["mypy"] = _run([str(VENV_BIN / "mypy"), "src"], repo_root)
    shadow_hits = shadow_before_use_violations(repo_root, changed_files)
    if shadow_hits:
        lines = [f"{f}: {msg}" for f, msgs in sorted(shadow_hits.items()) for msg in msgs]
        results["shadow_lint"] = (False, "\n".join(lines))
    else:
        results["shadow_lint"] = (True, "")
    stopped = [n for n in ("ruff", "mypy", "shadow_lint") if not results[n][0]]
    if stopped:
        # refused anyway: say so now, and do not queue a test run for a commit that will not pass
        print(f"gate_hook: {', '.join(stopped)} failed, so the tests were not started "
              "(fix that first; waiting for a turn would only delay the refusal)", flush=True)
        info["tests_not_started"] = stopped
        return results
    direct, fixture_only = classify_test_files(changed_files, repo_root)
    selected = set(direct)
    omitted = ""
    batch_files: list[str] = []
    batch_status: str | None = None
    batch_out = ""
    batch_budget = _FIXTURE_ONLY_BUDGET_SECS
    if len(fixture_only) > _PYTEST_FANOUT_CAP:
        ordered = sorted(fixture_only)
        batch_files = ordered[:_PYTEST_FANOUT_CAP]
        turn.ensure()
        batch_budget = _fixture_only_budget()
        batch_status, batch_out = _run_fixture_only_batch(batch_files, repo_root, batch_budget)
        info["fixture_budget_secs"] = batch_budget
        ran = batch_files if batch_status in ("passed", "failed") else []
        unrun = [f for f in ordered if f not in ran]
        omitted = (f"{len(unrun)} fixture-only files (hub-module fan-out, over cap "
                   f"{_PYTEST_FANOUT_CAP}): [{' '.join(unrun)}]")
        info["omitted_files"] = unrun
        outcome = (
            f"the first {_PYTEST_FANOUT_CAP} were tried inside a {batch_budget}s "
            f"budget and did not finish, so none of them ran" if batch_status == "timeout"
            else f"the first {_PYTEST_FANOUT_CAP} ran inside a {batch_budget}s "
                 f"budget, so these {len(unrun)} are the rest")
        info["omitted_reason"] = (
            f"each of these files imports a touched module only to seed data for some "
            f"other module's test (it does not exercise the touched module's own logic), "
            f"and there are {len(fixture_only)} of them, over the fan-out cap of "
            f"{_PYTEST_FANOUT_CAP}; {outcome}")
    else:
        selected |= fixture_only
    # THE gate_hook CORRELATION GAP:
    # added unconditionally, regardless of what changed_files resolved to -- see
    # _ALWAYS_INCLUDED_STATIC_SCANNERS' own module-level docstring. GATED ON THE FILE
    # ACTUALLY EXISTING under repo_root (not the raw constant): this module's own test
    # suite calls run_gates against synthetic tmp_path trees that never have these real
    # files, and this repo's own convention here is "pure, IO-only via tmp_path, no
    # subprocess" (test_gate_hook.py's own docstring); an existence check keeps that
    # true rather than forcing a real, unmockable pytest subprocess into every isolated
    # test of this function. The same check also means a future rename/deletion of one
    # of these files degrades to "silently stops being forced" rather than "gate_hook
    # crashes on a path that no longer exists." `always_included` names only the ones
    # NOT already reached by ordinary correlation, so the receipt can distinguish "ran
    # because it was touched" from "ran because it always does."
    existing_scanners = {
        s for s in _ALWAYS_INCLUDED_STATIC_SCANNERS | marked_scanners(repo_root)
        if (repo_root / s.split("::", 1)[0]).is_file()
    }
    always_included = sorted(existing_scanners - selected)
    info["always_included"] = always_included
    selected |= existing_scanners
    if not selected:
        # Unreachable while _ALWAYS_INCLUDED_STATIC_SCANNERS stays non-empty (every commit
        # now resolves at least those); kept as the honest fallback message for the one
        # way it could still fire: that constant emptied out from under this function.
        ran_note = (f" in the main run (the first {len(batch_files)} fixture-only files ran "
                    f"in the budgeted batch)" if batch_status in ("passed", "failed") else "")
        results["pytest"] = (
            True, f"SKIPPED: nothing ran{ran_note}; omitted {omitted}" if omitted
            else "no resolvable test files touched")
    else:
        import os

        test_files = sorted(selected)
        info["files_run"] = test_files
        env = dict(**{"TMPDIR": _SAFE_TMPDIR})

        # SCRUB GIT_* BEFORE SPAWNING PYTEST -- the 2026-08-27 shared-repo corruption
        # incident, found independently by three workers.
        # git EXPORTS GIT_DIR and GIT_INDEX_FILE (both ABSOLUTE) into every hook it runs FROM
        # A LINKED WORKTREE -- and this gate runs as a pre-commit hook, in worktrees, on every
        # commit. Those variables are inherited by the whole subprocess tree, and GIT_DIR
        # OVERRIDES REPOSITORY DISCOVERY ENTIRELY: `git -C /some/tmp/repo config user.email x`
        # writes to the REAL repo pointed at by GIT_DIR, not to /some/tmp/repo. `-C` chdirs;
        # it does NOT rescope the git directory. So every test fixture that builds its own
        # throwaway repo -- all of them correctly written, all of them `-C`-scoped -- was
        # operating on the fleet's shared repository instead. Observed damage: user.name/
        # user.email overwritten to test/test@test (mis-attributing real commits fleet-wide),
        # worktree HEADs repointed to a fabricated orphan branch `stray-history`, a fixture's
        # own `git worktree add` registered in the real repo's worktree list, and core.bare
        # set true on the main checkout (which makes `git status` refuse outright).
        # Scrubbing the whole GIT_* namespace rather than a denylist is deliberate: the vars
        # that redirect discovery are exactly the ones git adds to over time, and a test that
        # genuinely needs git state sets it explicitly per-subprocess, so nothing legitimate
        # depends on inheriting ours. THE FIXTURES WERE NEVER WRONG. The environment was.

        pytest_env, tmpdir_note = _pytest_env(os.environ, env)
        if tmpdir_note:
            # UNCONDITIONAL, never folded into a per-check status word (says so in the
            # verdict); printed here, once, regardless
            # of whether pytest itself goes on to pass, fail, skip, or time out.
            print(f"gate_hook: {tmpdir_note}")

        turn.ensure()        # the turn is taken before the limit is worked out: waiting is free
        pytest_env = {**pytest_env, "OSIRIS_GATE_IN_TURN": "1"}
        pytest_timeout, load1, files_scale = _load_scaled_pytest_timeout(len(test_files))
        # RECEIPT NAMES THE COMPUTED CAP, ALWAYS ASKED FOR: unlike the
        # load-only note this replaces, this fires whenever the cap actually moved from
        # the fixed baseline, regardless of WHICH factor moved it, load alone, files
        # alone, or both, so a scaled timeout is never silently indistinguishable from
        # the default just because load happened to be quiet.
        load_text = f"{load1:.1f}" if load1 is not None else "unavailable"
        load_note = (
            f" (1-min load {load_text}, {len(test_files)} scoped file(s) x{files_scale:.2f}, "
            f"timeout scaled to {pytest_timeout}s)"
            if pytest_timeout != _PYTEST_TIMEOUT_SECS else "")

        def _run_pytest() -> subprocess.CompletedProcess[str]:
            # THE DEADLOCK FIX, scaled by load AND scope: this subprocess's own
            # `timeout=pytest_timeout` (180s base,
            # scaled by ambient load and the scoped file-set's own size, the LAST resort,
            # same role as a hand-run's outer shell `timeout 1500`, just enforced in-
            # process here). The new inner
            # layers apply UNCONDITIONALLY, with no flag needed here: pytest.ini's
            # `timeout`/`timeout_method`/`faulthandler_timeout` and addopts'
            # `--max-worker-restart` (pyproject.toml) are read from the project root
            # regardless of the CLI args this call passes, so a per-test hang or a dead
            # xdist worker is now caught well inside this outer ceiling, not merely by it.
            # `-p no:cacheprovider` matches the fleet's own hand-run convention:
            # a scoped gate run under real multi-agent contention gains nothing from
            # writing/reading .pytest_cache and it is one less thing racing another
            # concurrent gate_hook run in a sibling worktree.
            return subprocess.run(
                [str(VENV_BIN / "pytest"), *test_files, "-q", "-p", "no:cacheprovider",
                 f"--junitxml={_junit_path(repo_root, 'main')}",
                 "-n", str(_xdist_workers())], cwd=repo_root,
                capture_output=True, text=True, check=False,
                env=pytest_env, timeout=pytest_timeout,
            )

        # TOLERANCE, NOT BLINDNESS: the ambient-load theory holds -- #197's own root causes
        # reproduce under ordinary host contention with no concurrent gate run required, so a
        # single hang is not proof of a real problem; one specimen, commit 40dfcca, was
        # CORRECT and did not reproduce on retry. Retried ONE extra attempt only, on TIMEOUT
        # alone -- never on a genuine
        # assertion failure, which still refuses on the first attempt with no second chance.
        # The retry's own outcome is never silently folded into a plain "ok": passing only
        # on the second attempt gets its OWN status word (PASSED-ON-RETRY, `_status_word`
        # below), reported exactly like SKIPPED/RATCHET-DEBT -- a receipt that cannot tell
        # "passed first try" from "passed on retry" has stopped being a gate. Timing out
        # TWICE in a row is a stronger signal than once and still refuses, unconditionally.
        retried = False
        try:
            try:
                proc = _run_pytest()
            except subprocess.TimeoutExpired:
                retried = True
                proc = _run_pytest()
            ok = proc.returncode == 0
            out = ((proc.stdout or "") + (proc.stderr or "")).strip()
            info["rc"] = proc.returncode
            info["summary"] = pytest_summary_line(out)
            if proc.returncode == _PYTEST_EXIT_NO_TESTS_COLLECTED:
                # THE SAME DISEASE THIS FUNCTION'S OWN DOCSTRING NAMES, ONE LAYER DOWN.
                # The "nothing SELECTED" case above is handled honestly. This is "something
                # was selected, and pytest collected ZERO TESTS FROM IT" -- pytest exits 5,
                # and a bare `returncode == 0` read it as a FAILURE. It is not: pytest ran
                # perfectly and had nothing to run. Reporting "not run" as "failed" is the
                # mirror of reporting it as "passed", and equally a gate that cannot tell
                # the two apart.
                # LIVE SPECIMEN (2026-08-27): a commit touching ONLY tests/conftest.py.
                # conftest is a real file under tests/, so classify_test_files selects it;
                # it declares fixtures and defines no test functions; pytest exits 5; the
                # gate refused a clean commit. Any tests/ file with no test functions does
                # this. Found by the gate refusing this very fix's own companion commit.
                # `ok` STAYS TRUE, for the identical reason the SKIPPED path gives: a file
                # with nothing runnable in it is ruff/mypy's business, not grounds to refuse
                # an otherwise-clean commit. Only the REPORTING changes -- and it gets its
                # own word, never folded into a plain "ok".
                ok = True
                tail = f" (also omitted {omitted})" if omitted else ""
                results["pytest"] = (
                    True,
                    f"NO TESTS: pytest collected zero tests from the "
                    f"{len(test_files)} selected file(s) [{' '.join(test_files)}]{tail}. "
                    f"NOT a pass and NOT a failure: nothing ran, because these files "
                    f"declare no test functions (a conftest, a fixtures module). Coverage "
                    f"for this change comes from ruff/mypy only; if that is not enough for "
                    f"what you changed, run the affected tests yourself before merging.\n"
                    f"{out}")
            elif ok and retried:
                tail = f" (also omitted {omitted})" if omitted else ""
                results["pytest"] = (
                    True,
                    f"PASSED ON RETRY: timed out after {pytest_timeout}s{load_note} on the "
                    f"first attempt, then passed clean on an immediate second attempt "
                    f"[{' '.join(test_files)}]{tail}. NOT a plain pass: the first "
                    f"attempt's hang is real signal; a PATTERN of retries "
                    f"across commits, not just one, is what would prove the ambient-load "
                    f"limb rather than merely lean toward it.\n{out}")
            elif ok and omitted:
                # ran clean, but NOT the whole relevant set -- must not read as a plain "ok"
                results["pytest"] = (
                    True, f"SKIPPED (partial): ran {len(test_files)} clean, omitted "
                          f"{omitted}\n{out}")
            elif (not ok and _pytest_sole_failure_is_ratchet_ceiling(out)
                    and _is_merge_context(repo_root)):
                # Decided: the gate TOLERATES the split rather than
                # demanding the ratchet move in the same commit as a merge (impossible to
                # author freely into a merge commit's own tree without amending it) -- never
                # refused, but never a plain "ok" either, so the debt cannot go unnoticed.
                results["pytest"] = (
                    True,
                    "RATCHET-DEBT: merge commit exceeds the tool-contract ceiling before "
                    "its own follow-up \"ratchet:\" commit lands (a known pattern; this "
                    "house's practice raises the ceiling as a deliberate "
                    "later commit, never atomically with the growth-causing merge). NOT "
                    "refused, but the VERY NEXT commit must raise TOOL_CONTRACT_CEILING_"
                    f"CHARS, or this stops being tolerated.\n{out}")
            else:
                tail = f" (also omitted {omitted})" if omitted else ""
                retry_note = " (unchanged after an immediate retry)" if retried else ""
                results["pytest"] = (
                    ok, f"[{' '.join(test_files)}]{tail}{retry_note}{load_note}\n{out}")
        except subprocess.TimeoutExpired:
            # A DISTINCT WORD FROM "FAILED" (same discipline as smoke_chrome's
            # timeout-vs-refusal split): a hang past _PYTEST_TIMEOUT_SECS is not proven to be
            # the code's fault on its own -- but TWO timeouts in a row (the retry above
            # exhausted, this is the second) is a materially stronger signal than one, and
            # still refuses unconditionally. `_status_word` below renders this as TIMEOUT,
            # never FAILED.
            tail = f" (also omitted {omitted})" if omitted else ""
            info["rc"] = "timeout"
            results["pytest"] = (
                False,
                f"TIMED OUT TWICE: {pytest_timeout}s{load_note} on the first attempt AND an "
                f"immediate retry (tolerance exhausted) under real ambient fleet "
                f"load (not a proven code failure -- see the DB-contention negative "
                f"control) [{' '.join(test_files)}]{tail}")
    # THE gate_hook CORRELATION GAP: disclosed on
    # every path through the block above, uniformly, rather than threaded into each
    # branch's own message individually -- a reader must always be able to tell "ran
    # because it was touched" from "ran because it always does," on a pass, a skip, a
    # timeout, or a refusal alike.
    if batch_status in ("passed", "failed"):
        info["files_run"] = sorted(set(info["files_run"]) | set(batch_files))
        batch_summary = pytest_summary_line(batch_out)
        if batch_summary:
            main = info.get("summary")
            info["summary"] = (f"{main}; fixture-only batch: {batch_summary}" if main
                               else f"fixture-only batch: {batch_summary}")
    if batch_status == "failed":
        main_ok, main_msg = results.get("pytest", (True, ""))
        results["pytest"] = (
            False,
            f"[fixture-only files run inside the {batch_budget}s budget: "
            f"{' '.join(batch_files)}]\n{batch_out}"
            + ("" if main_ok else f"\n--- main run ---\n{main_msg}"))
    if "pytest" in results and not results["pytest"][0]:
        digest = "\n".join(d for d in (
            failed_tests_digest(_junit_path(repo_root, "main"), "main run"),
            failed_tests_digest(_junit_path(repo_root, "batch"), "fixture-only batch")) if d)
        if digest:
            results["pytest"] = (False, f"{digest}\n{results['pytest'][1]}")
    if always_included and "pytest" in results:
        ok_prev, msg_prev = results["pytest"]
        results["pytest"] = (
            ok_prev,
            f"{msg_prev}\n[always-included static scanner(s), never correlated by "
            f"changed_files: {' '.join(always_included)}]")
    return results


def _status_word(ok: bool, detail: str) -> str:
    """"ok" / "SKIPPED" / "TIMEOUT" / "FAILED" / "RATCHET-DEBT" / "PASSED-ON-RETRY": never
    collapses a not-run result into the same word as a genuine pass, never
    collapses a hang into the same word as a real assertion failure, never
    collapses a known, narrowly-scoped ratchet-lag pass-through into a plain "ok" either,
    and never collapses a pass that only happened on a timeout retry into
    the same "ok" as a clean first attempt (a deliberate tolerance remedy): a receipt that
    cannot tell "passed first try" from "passed on retry" has stopped being a
    gate."""
    if not ok:
        return "TIMEOUT" if detail.startswith("TIMED OUT") else "FAILED"
    if detail.startswith("SKIPPED"):
        return "SKIPPED"
    if detail.startswith("RATCHET-DEBT"):
        return "RATCHET-DEBT"
    if detail.startswith("PASSED ON RETRY"):
        return "PASSED-ON-RETRY"
    return "ok"


def changed_files_staged(repo_root: Path = REPO_ROOT) -> list[str]:
    ok, out = _run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"], repo_root)
    return [line for line in out.splitlines() if line] if ok else []


def _staged_diff_digest(repo_root: Path = REPO_ROOT) -> str:
    """SHA-256 of the full staged patch text (`git diff --cached`, CONTENT not just names,
    since a same-file content race would show identical file lists
    with different bodies). A failed `git diff` hashes the empty string, same as "nothing
    staged": comparing two digests never needs a separate ok-flag branch."""
    ok, out = _run(["git", "diff", "--cached"], repo_root)
    return hashlib.sha256((out if ok else "").encode()).hexdigest()


def changed_files_for_commit(repo_root: Path, sha: str) -> list[str]:
    ok, out = _run(
        ["git", "diff-tree", "--no-commit-id", "--name-only", "-r", sha], repo_root)
    return [line for line in out.splitlines() if line] if ok else []


_HUNK_HEADER = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _added_line_ranges(repo_root: Path, file: str) -> list[tuple[int, int]]:
    """New-file line ranges this STAGED diff actually adds or modifies, read from `git diff
    --cached -U0`'s own hunk headers (`@@ -a,b +c,d @@` -> the `+c,d` side only), never the
    whole file, so a function merely sitting near an edit is never wrongly flagged as
    touched. A hunk with `+c,0` (pure deletion at that point, nothing added on the new-file
    side) contributes no range."""
    ok, out = _run(["git", "diff", "--cached", "-U0", "--", file], repo_root)
    if not ok:
        return []
    ranges: list[tuple[int, int]] = []
    for line in out.splitlines():
        m = _HUNK_HEADER.match(line)
        if not m:
            continue
        start = int(m.group(1))
        count = int(m.group(2)) if m.group(2) is not None else 1
        if count == 0:
            continue
        ranges.append((start, start + count - 1))
    return ranges


def _is_receipt_shaped(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """#117's own mechanical trigger: decorated `@mcp.tool()` (an MCP
    tool's return value IS the receipt every caller trusts) or annotated `-> dict[str, Any]`
    (a hand-assembled dict receipt, #117's own named specimen shape). Matches the SHAPE only,
    never inspects the body: whether it actually HAS a derivation problem is the judgment
    call the printed question hands to whoever reads it, not this function's to make."""
    for dec in node.decorator_list:
        if (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)
                and dec.func.attr == "tool"):
            return True
    ret = node.returns
    if (isinstance(ret, ast.Subscript) and isinstance(ret.value, ast.Name)
            and ret.value.id == "dict"):
        sl = ret.slice
        if isinstance(sl, ast.Tuple) and len(sl.elts) == 2:
            key, val = sl.elts
            if (isinstance(key, ast.Name) and key.id == "str"
                    and isinstance(val, ast.Name) and val.id == "Any"):
                return True
    return False


DERIVATION_TRACE_QUESTION = (
    "DERIVATION TRACE: a reviewer question, never a gate; "
    "does not affect this commit's PASS/FAIL. For every field the function(s) below return: "
    "is it templated from a locally-computed variable that was actually forced through the "
    "real branch/exception/return path? Or could it be a string literal that isn't, or a raw "
    "args.get()/parameter echo standing in for a value that should have been resolved first?"
)


def receipt_shaped_touches(repo_root: Path, changed_files: list[str]) -> dict[str, list[str]]:
    """{file: [function names]} for every function this STAGED diff adds or modifies (not
    merely a touched FILE: `_added_line_ranges` scopes to the diff's own hunks) whose
    signature is receipt-shaped (`_is_receipt_shaped`). Print-only input to the nudge in
    `cmd_precommit`'s own report; never touches `ok`/the exit code: a mechanical trigger for
    a human/agent judgment call, the same honest split endorsed for #117 piece (b)
    generally (piece (a), the automatable half, already ships as its own behavioral test,
    tests/test_receipt_vocabulary.py)."""
    out: dict[str, list[str]] = {}
    for f in changed_files:
        if not f.endswith(".py"):
            continue
        path = repo_root / f
        if not path.is_file():
            continue
        try:
            tree = ast.parse(path.read_text())
        except (OSError, SyntaxError):
            continue
        ranges = _added_line_ranges(repo_root, f)
        if not ranges:
            continue
        names: list[str] = []
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            if not _is_receipt_shaped(node):
                continue
            # start at the FIRST DECORATOR's own line, not `node.lineno` (which is the `def`
            # line even for a decorated function, ast's own behavior since 3.8) -- a diff that
            # only ADDS `@mcp.tool()` above an already-existing function must still count as
            # touching it.
            start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
            end = node.end_lineno if node.end_lineno is not None else node.lineno
            if any(a <= end and start <= b for a, b in ranges):
                names.append(node.name)
        if names:
            out[f] = names
    return out


def _print_skip_detail(out: str, indent: str = "    ") -> None:
    """`run_gates` puts the omitted-files
    summary on the FIRST line of a SKIPPED detail, with the pytest run's own (potentially
    long) output following after a newline. The callers here used to print only
    `out.splitlines()[-15:]` -- the LAST N lines of the WHOLE blob -- so a pytest run longer
    than the cap silently scrolled the summary line out entirely: the headline still read
    "SKIPPED (partial)" (honest) but named no files (useless). #117's shape one layer down
    from where it was last caught (the audit's own "17/18 pass" headline).

    The summary line is therefore ALWAYS printed here, in full, never subject to the tail
    cap below (which still applies to whatever run output follows it, for diagnostic
    context). If the summary line ITSELF is too long to show in full, it is truncated with
    an explicit marker naming how much was cut: "could not
    show" must never render as "nothing to show." The file COUNT (stated by `run_gates`
    before the bracketed name list) always survives the cap even when the names don't."""
    head, _, body = out.partition("\n")
    if len(head) > _SKIP_SUMMARY_DISPLAY_CAP:
        print(f"{indent}{head[:_SKIP_SUMMARY_DISPLAY_CAP]}")
        print(f"{indent}...TRUNCATED FOR DISPLAY ({len(head) - _SKIP_SUMMARY_DISPLAY_CAP} "
              "more chars elided here -- not silently dropped, just not shown in full)")
    else:
        print(f"{indent}{head}")
    if body.strip():
        for line in body.splitlines()[-15:]:
            print(f"{indent}{line}")


def _pytest_result_line(info: dict[str, Any]) -> str:
    """The one line every run prints about pytest, a pass included: pytest's own closing
    line (counts), how many files ran and how many were left out. A run with no closing
    line says so in words instead of printing nothing."""
    files_run = info.get("files_run") or []
    omitted = info.get("omitted_files") or []
    summary = info.get("summary")
    if not files_run:
        result = "pytest did not run (no test files resolved)"
    elif summary:
        result = summary
    elif info.get("rc") == "timeout":
        result = "NO SUMMARY (pytest timed out)"
    else:
        result = f"NO SUMMARY LINE in pytest's output (exit code {info.get('rc')})"
    return f"  result: {result}; files run: {len(files_run)}; files omitted: {len(omitted)}"


def _print_unverified(info: dict[str, Any]) -> None:
    """Every file that did NOT run and why, in full: the verdict word alone ("UNVERIFIED")
    says something was left out, this says what."""
    omitted = info.get("omitted_files") or []
    print(f"  UNVERIFIED, NOT RUN ({len(omitted)} file(s)): {info.get('omitted_reason')}")
    print(textwrap.fill(" ".join(omitted), width=100, initial_indent="    ",
                        subsequent_indent="    ", break_long_words=False,
                        break_on_hyphens=False))


def _report(
    label: str, results: dict[str, tuple[bool, str]], info: dict[str, Any] | None = None,
) -> bool:
    all_ok = all(ok for ok, _ in results.values())
    statuses = {name: _status_word(ok, out) for name, (ok, out) in results.items()}
    omitted_files = list(info.get("omitted_files") or []) if info else []
    if not all_ok:
        verdict = "FAIL"
    elif "SKIPPED" in statuses.values():
        verdict = (f"PASS (UNVERIFIED: {len(omitted_files)} file(s) did NOT run, named below)"
                   if omitted_files else
                   "PASS (UNVERIFIED: see SKIPPED below, not the same as a real pass)")
    elif "RATCHET-DEBT" in statuses.values():
        verdict = "PASS (RATCHET DEBT: see below, the next commit must raise the ceiling)"
    elif "PASSED-ON-RETRY" in statuses.values():
        verdict = "PASS (PASSED ON RETRY: see below, timed out once under transient host " \
                  "contention then passed clean)"
    else:
        verdict = "PASS"
    print(f"gate_hook[{label}]: {verdict}")
    if info is not None and "pytest" in results:
        print(_pytest_result_line(info))
        if omitted_files:
            _print_unverified(info)
    for name, (ok, out) in results.items():
        print(f"  {name}: {statuses[name]}")
        if statuses[name] in ("SKIPPED", "RATCHET-DEBT", "PASSED-ON-RETRY"):
            if name == "pytest" and statuses[name] == "SKIPPED" and omitted_files:
                # the names are already printed in full above; do not list them twice
                _, _, body = out.partition("\n")
                out = (f"SKIPPED (partial): {len(info['files_run'])} ran clean, "
                       f"{len(omitted_files)} omitted (named above)\n{body}"
                       if info else out)
            _print_skip_detail(out)
        elif not ok:
            names, rest = _split_failed_names(out)
            for line in names[:_FAILED_NAMES_SHOWN]:
                print(f"    {line}")
            if len(names) > _FAILED_NAMES_SHOWN:
                print(f"    ... {len(names) - _FAILED_NAMES_SHOWN} more, all in the junit files")
            for line in rest[-15:]:
                print(f"    {line}")
    return all_ok


_FAILED_NAMES_SHOWN = 40


def _split_failed_names(out: str) -> tuple[list[str], list[str]]:
    """The head of a failed pytest message that names the failed tests (the blocks that
    `failed_tests_digest` writes) apart from the rest: the log shows the names whole and then only
    the end of what pytest said, so a long output never cuts the names off."""
    lines = out.splitlines()
    n = 0
    while n < len(lines) and (lines[n].startswith("FAILED TESTS") or (
            n and lines[n].startswith("  ") and lines[n - 1].startswith(("FAILED TESTS", "  ")))):
        n += 1
    return lines[:n], lines[n:]


def cmd_precommit(*, enforce: bool | None = None) -> int:
    """`enforce=None` (the real CLI path) reads `Settings.osiris_gate_hook_enforce`; a caller
    (tests, `--audit`'s own dry-run reasoning) may pass it explicitly instead, same DI shape
    `cmd_deploy`'s injected callables already use in this repo, never a bespoke test hook."""
    if enforce is None:
        from src.config.settings import get_settings

        enforce = get_settings().osiris_gate_hook_enforce
    changed = changed_files_staged(REPO_ROOT)
    if not changed:
        print("gate_hook: nothing staged, nothing to gate")
        return 0
    stage_before = _staged_diff_digest(REPO_ROOT)
    info: dict[str, Any] = {}
    results = run_gates(REPO_ROOT, changed, info)
    stage_after = _staged_diff_digest(REPO_ROOT)
    all_ok = _report("staged", results, info)
    touches = receipt_shaped_touches(REPO_ROOT, changed)
    if touches:
        print(DERIVATION_TRACE_QUESTION)
        for f, names in sorted(touches.items()):
            print(f"  {f}: {', '.join(sorted(names))}")
    if stage_before != stage_after:
        now = set(changed_files_staged(REPO_ROOT))
        moved = sorted(now ^ set(changed))
        detail = (f"file set changed: {', '.join(moved)}" if moved
                  else "same files, staged content changed")
        print(
            "gate_hook[staged]: RACE: the staged tree changed WHILE the gates above "
            "were running (a concurrent git add landing mid-run is a known TOCTOU "
            "hazard, proven live: git does not hold the index lock across a "
            "pre-commit hook's own execution). The results above describe a tree that "
            f"no longer exists and are not evidence about what is about to be "
            f"committed. {detail}")
        if not enforce:
            print("gate_hook: NOT ENFORCED (osiris_gate_hook_enforce=False): would "
                  "have refused this commit for a stage race, letting it through")
            return 0
        print("gate_hook: REFUSED — staged content raced with the gate run and "
              "enforcement is armed")
        return 1
    if all_ok:
        return 0
    if not enforce:
        print("gate_hook: NOT ENFORCED (osiris_gate_hook_enforce=False): would have "
              "refused this commit, letting it through")
        return 0
    print("gate_hook: REFUSED: a gate failed and enforcement is armed")
    return 1


def cmd_audit(rev_range: str) -> int:
    import tempfile

    ok, out = _run(["git", "log", "--reverse", "--format=%H", rev_range], REPO_ROOT)
    if not ok:
        print(f"gate_hook: could not resolve range {rev_range!r}: {out}", file=sys.stderr)
        return 1
    shas = [line for line in out.splitlines() if line]
    print(f"gate_hook audit: {len(shas)} commits in {rev_range}")
    print("NOTE: pytest is scoped to each commit's own resolved test files (same rule the "
          "live hook uses); this is a per-commit re-derivation, not a re-run of the whole "
          "historical suite, and every DB-touching test still runs against the shared dev "
          "Postgres each of these worktrees points at (same instance the live fleet is "
          "using right now); sequential, never parallel, to avoid compounding previously "
          "measured cross-process contention (#112).")
    fails: list[str] = []
    timeouts: list[str] = []
    skipped: list[str] = []
    ratchet_debt: list[str] = []
    retried: list[str] = []
    with tempfile.TemporaryDirectory(prefix="gate-audit-") as tmp:
        tmp_path = Path(tmp)
        for i, sha in enumerate(shas, 1):
            short = sha[:7]
            wt = tmp_path / short
            wok, wout = _run(["git", "worktree", "add", "--detach", "-q", str(wt), sha],
                              REPO_ROOT)
            if not wok:
                print(f"[{i}/{len(shas)}] {short}: worktree add FAILED: {wout}")
                fails.append(short)
                continue
            changed = changed_files_for_commit(REPO_ROOT, sha)
            results = run_gates(wt, changed)
            all_ok = all(v[0] for v in results.values())
            statuses = {name: _status_word(*v) for name, v in results.items()}
            # A skip is NEVER folded into "PASS" -- it gets its own verdict
            # word even though `all_ok` (the enforcement-relevant bit) is still True.
            if not all_ok:
                verdict = "FAIL"
            elif "SKIPPED" in statuses.values():
                verdict = "UNVERIFIED"
            elif "RATCHET-DEBT" in statuses.values():
                verdict = "RATCHET-DEBT"
            elif "PASSED-ON-RETRY" in statuses.values():
                verdict = "PASSED-ON-RETRY"
            else:
                verdict = "PASS"
            detail = ", ".join(f"{name}={statuses[name]}" for name in sorted(statuses))
            print(f"[{i}/{len(shas)}] {short}: {verdict} ({detail})")
            if not all_ok:
                if statuses["pytest"] == "TIMEOUT" and all(
                    ok for name, (ok, _) in results.items() if name != "pytest"
                ):
                    timeouts.append(short)
                else:
                    fails.append(short)
            elif verdict == "UNVERIFIED":
                skipped.append(short)
            elif verdict == "RATCHET-DEBT":
                ratchet_debt.append(short)
            elif verdict == "PASSED-ON-RETRY":
                retried.append(short)
            for name, (ok2, out2) in results.items():
                if statuses[name] in ("SKIPPED", "RATCHET-DEBT", "PASSED-ON-RETRY"):
                    print(f"    {name} tail:")
                    _print_skip_detail(out2, indent="      ")
                elif not ok2:
                    print(f"    {name} tail:")
                    for line in out2.splitlines()[-10:]:
                        print(f"      {line}")
            _run(["git", "worktree", "remove", "--force", str(wt)], REPO_ROOT)
    settled = (len(shas) - len(fails) - len(timeouts) - len(skipped) - len(ratchet_debt)
               - len(retried))
    print(f"gate_hook audit: {settled}/{len(shas)} would have passed cleanly and VERIFIED")
    if skipped:
        print(f"UNVERIFIED (passed, but at least one gate was skipped: not proof of "
              f"correctness, only absence of a caught problem): {', '.join(skipped)}")
    if ratchet_debt:
        print(f"RATCHET DEBT (merge landed over the tool-contract ceiling before its own "
              f"follow-up ratchet-raise commit, a known pattern, not refused but not a "
              f"plain pass): {', '.join(ratchet_debt)}")
    if retried:
        print(f"PASSED ONLY ON RETRY (timed out once under transient host contention then "
              f"passed clean, not refused but not a plain first-try pass "
              f"either; a PATTERN here across an audit range is the real signal): "
              f"{', '.join(retried)}")
    if fails:
        print(f"WOULD HAVE BEEN REFUSED (real gate failure): {', '.join(fails)}")
    if timeouts:
        print(f"TIMED OUT TWICE IN A ROW, NOT PROVEN A REAL FAILURE (ruff/mypy clean, "
              f"pytest hung on both the first attempt and an immediate retry: "
              f"see the DB-contention negative control): {', '.join(timeouts)}")
    if not fails and not timeouts:
        print("NONE would have been refused: no false positives against real, "
              "genuinely-gated history")
    return 1 if fails or timeouts else 0


def hook_status(repo_root: Path = REPO_ROOT) -> str:
    """Is the pre-commit gate actually installed, and is it the CURRENT tracked version?
    #133's own install-verification counterpart of `push_guard.hook_status`, wired into `osiris
    deploy`'s report the same way so a MISSING gate hook is exactly as visible as a missing
    push guard. Deliberately NOT `git config core.hooksPath` (that stays #103's landmine,
    machine-wide and therefore wrong for this repo's own gate): `install_gate_hook.sh` copies
    the tracked `.githooks/pre-commit` shim directly into this repo's SHARED `.git/hooks/
    pre-commit`, repo-scoped by construction, the exact mechanism `install_push_guard_hook.sh`
    already proved for pre-push. NEVER raises; any read failure is its own honest status
    string, same fail-open discipline as `push_guard.hook_status`."""
    common_dir = git_common_dir(repo_root)
    if common_dir is None:
        return "gate_hook hook: not a git checkout: nothing to verify"
    tracked = repo_root / ".githooks" / "pre-commit"
    installed = common_dir / "hooks" / "pre-commit"
    if not tracked.is_file():
        return "gate_hook hook: SOURCE MISSING (.githooks/pre-commit not found in this tree)"
    if not installed.is_file():
        return ("gate_hook hook: NOT INSTALLED: run "
                "scripts/install_gate_hook.sh (commits from any worktree are UNGATED at the "
                "hook layer until this is fixed; osiris_gate_hook_enforce still governs "
                "whether an installed hook actually refuses)")
    try:
        current = tracked.read_bytes() == installed.read_bytes()
    except OSError as exc:
        return f"gate_hook hook: could not compare installed vs. tracked ({exc}): UNKNOWN"
    if current:
        return "gate_hook hook: installed and current"
    return ("gate_hook hook: STALE: installed copy differs from the tracked source, "
            "re-run scripts/install_gate_hook.sh")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--audit", metavar="A..B",
                         help="retroactive dry-audit over a commit range, e.g. db8e3e9..HEAD")
    args = parser.parse_args(argv)
    try:
        if args.audit:
            return cmd_audit(args.audit)
        return cmd_precommit()
    except Exception as exc:  # noqa: BLE001 -- the escape hatch: with
        # core.hooksPath wired fleet-wide, a bug INSIDE this diagnostic's own code must never
        # be the thing that blocks every seat's commit. A genuine gate failure (ruff/mypy/
        # pytest finding a real problem) is caught and returned as an ordinary nonzero exit
        # by cmd_precommit/cmd_audit themselves and never reaches this branch: only an
        # unhandled internal exception (a bug in gate_hook.py itself) does, and it fails
        # OPEN, loudly, rather than wedging the shared tree.
        print(f"gate_hook: INTERNAL ERROR ({type(exc).__name__}: {exc}): failing OPEN, "
              f"never blocking a commit for a bug in the diagnostic itself", file=sys.stderr)
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
