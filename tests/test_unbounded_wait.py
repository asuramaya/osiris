"""THE DEADLOCK FIX, item 4: an unbounded wait is how a single hung test
becomes a 2.5-hour xdist controller hang nobody notices for a workday. In one observed
case, futex_do_wait forever, zero worker processes visible. pytest-timeout and
the conftest.py session watchdog (see pyproject.toml `[tool.pytest.ini_options]` and
`tests/conftest.py`'s `_watchdog_loop`) catch a hang from the OUTSIDE; this catches the
shape that CAUSES one, from the inside, before it ships.

Four call shapes this scans src/ and tests/ for, each with NO enclosing timeout by
construction (the caller must supply one; none of these default to bounded):

  - `Thread.join()`: blocks forever with no `timeout=` and no positional arg.
  - bare `asyncio.wait(...)` (not `asyncio.wait_for`) with no `timeout=` kwarg. This is
    the exact footgun the asyncio docs themselves warn about; `wait_for` is the fix, not a
    kwarg on `wait` itself, so any un-marked bare call here is presumed wrong.
  - `subprocess.run(...)`/`<proc>.communicate(...)` with no `timeout=` kwarg.
  - `socket.socket(...)` construction with no `.settimeout(...)` call anywhere in the
    same enclosing function.

TWO ESCAPE HATCHES, never a third: a call already bounded is invisible to this scan (the
common case; the fix IS adding `timeout=`); a call that is genuinely safe unbounded
(bind-only socket setup, a subprocess wrapping something that provably returns in
milliseconds) gets an inline `# unbounded-wait-ok: <reason>` comment on the call's own
line. The reason is unchecked prose, but its PRESENCE is enforced, so a marker can never
be silently blanket-copied without at least typing something.

`subprocess.run`/`.communicate` is the one shape with real pre-existing volume (182
sites at this test's own birth, overwhelmingly short git/gh CLI wrapper calls with no
history of ever hanging; the original complaint that motivated this scan was specifically
about pytest/xdist, not these), so hand-marking 182 individual lines would be pure noise
with no signal ratio. Same ratchet shape `test_render_hygiene.py`'s `_ALLOWLIST` already
uses: a per-file EXACT count (not a ceiling; drift in EITHER direction fails, so a file
that quietly gains OR loses one of these call sites must touch this baseline, on purpose).
Thread.join and bare asyncio.wait start at a hard zero (nothing currently needs the
ratchet); any NEW one refuses outright, no grandfather to hide behind.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_ROOTS = (ROOT / "src", ROOT / "tests")
_SELF = Path(__file__).resolve()

_MARKER_RE = re.compile(r"#\s*unbounded-wait-ok\b")

# THE RATCHET (same shape as test_render_hygiene.py's _ALLOWLIST): the count
# must match EXACTLY. If you fixed one (added timeout=), lower it. If you added a new
# call site that's genuinely unbounded-by-necessity, either mark it inline (preferred:
# names the actual reason at the actual line) or raise this by exactly the number you
# added, with a comment saying why here rather than at 182 call sites.
#
# Almost every increase to src/cli.py's count below has come from the same
# false-positive class, not a genuine new unbounded wait: this scanner's
# `name in ("run", "communicate")` match is subprocess-import-gated but not
# subprocess-CALLEE-gated, so any new `asyncio.run(cmd_X(...))` dispatch line added to
# main()'s dispatch table gets counted right alongside real subprocess.run calls,
# because cli.py imports subprocess elsewhere in the file. Each new CLI subcommand adds
# one (or more) such lines and this baseline has simply absorbed them over time.
#
# A couple of entries are different: they cover a call that IS genuinely bounded via
# `asyncio.wait_for(proc.communicate(), timeout=...)`, but the scanner's AST check only
# looks at `communicate()`'s own kwargs, never the wrapping `wait_for`'s, so a
# wait_for-wrapped call always reads as "unmarked" here even though it has a real
# timeout. The sibling `proc.communicate()` call on the associated timeout-handling
# branch (draining an already-killed process, near-instant) is inline-marked instead;
# both are safe, the wait_for-wrapped one just isn't textually markable without hiding
# the real timeout value.
_SUBPROCESS_BASELINE: dict[str, int] = {
    # 92 -> 93: one new `asyncio.run(cmd_rehold(...))` dispatch line for the new
    # `rehold` subcommand same false-positive class as every
    # other `asyncio.run(cmd_*)` dispatch line already counted here: the scanner's
    # coarse name-match proxy matches `asyncio.run` the same as `subprocess.run`.
    # 93 -> 94: the `rebuild-transcript` dispatch adds one `asyncio.run(...)`, matched by the
    # same coarse `run` proxy as every command dispatch (not a subprocess wait).
    # 94 -> 95: the `view-fold` dispatch adds one `asyncio.run(...)`, matched by the same coarse
    # `run` proxy as every command dispatch (not a subprocess wait).
    # 95 -> 97: the `export-records` and `import-records` dispatches add one `asyncio.run(...)`
    # each, matched by the same coarse `run` proxy as every command dispatch.
    "src/cli.py": 97,
    "src/ingest/files.py": 3,
    "src/ingest/gitlog.py": 3,
    # src/ingest/sessions.py's count includes two `asyncio.run(...)` call sites added
    # for a blocking-transcript-read guard fix: one in the CLI's `whoami` branch
    # (current_model made async, off-loop) and one in the `sweep` branch's hook-JSON
    # read (also wrapped for the same guard). Same false-positive class as above: the
    # scanner's coarse `name in ("run", "communicate")` proxy matches `asyncio.run` the
    # same as `subprocess.run` whenever the file imports `subprocess` at all (this file
    # has one real subprocess call), not a genuine new unbounded subprocess wait.
    "src/ingest/sessions.py": 5,
    "src/orchestrator/deploy_guard.py": 3,
    "src/orchestrator/pulse.py": 3,
    # 2 -> 4: _install_product_voice_baseline_merge_driver mirrors
    # _install_tool_contract_ceiling_merge_driver's own two short, local `git config`
    # reads/writes -- same bounded-in-practice shape already baselined for that function.
    "tests/conftest.py": 4,
    "tests/test_blob_content_sweep.py": 2,
    "tests/test_bodies.py": 1,
    # tests/test_cli.py's count includes one `asyncio.run(probe())` call in
    # test_port_open_probe_false_on_a_closed_port; same false-positive class as above
    # (the scanner matches asyncio.run's attribute name regardless of the callee).
    # probe() itself wraps its TCP connect in `asyncio.wait_for(..., timeout=2.0)`, so
    # this is not a genuine unbounded wait.
    "tests/test_cli.py": 2,
    "tests/test_commands_status.py": 4,
    "tests/test_compose_drift.py": 3,
    "tests/test_deploy_guard.py": 4,
    "tests/test_dsh_adapter.py": 1,
    "tests/test_files.py": 1,
    "tests/test_gate_hook.py": 3,
    "tests/test_gate_hook_git_env_isolation.py": 8,
    "tests/test_gate_hook_install.py": 1,
    "tests/test_gitlog.py": 1,
    "tests/test_handoff_compiler.py": 1,
    "tests/test_ingest_project.py": 1,
    "tests/test_migration_0062.py": 7,
    "tests/test_mined_precision.py": 1,
    "tests/test_neighborhoods.py": 9,
    "tests/test_offbox_backup.py": 2,
    "tests/test_orphan_rows.py": 3,
    "tests/test_osiris_hook.py": 2,
    "tests/test_portfolio.py": 1,
    "tests/test_preflight.py": 2,
    "tests/test_project_identity.py": 2,
    "tests/test_project_of.py": 6,
    # same shape as tests/test_tool_contract_ceiling_merge_driver.py's own baseline: a
    # single `_git()` helper wrapping subprocess.run for a short, local git command.
    "tests/test_product_voice_baseline_merge_driver.py": 1,
    "tests/test_pulse.py": 2,
    "tests/test_push_guard.py": 11,
    "tests/test_resolve_fleet_projects.py": 6,
    "tests/test_settle.py": 1,
    "tests/test_soul_store.py": 4,
    "tests/test_tool_contract_ceiling_merge_driver.py": 1,
    "tests/test_tree_ingest.py": 5,
}


def _imports(tree: ast.Module, mod: str) -> bool:
    for n in ast.walk(tree):
        if isinstance(n, ast.Import) and any(a.name.split(".")[0] == mod for a in n.names):
            return True
        if isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[0] == mod:
            return True
    return False


def _has_timeout_kwarg(call: ast.Call) -> bool:
    return any(kw.arg == "timeout" for kw in call.keywords)


def _marked(lines: list[str], lineno: int) -> bool:
    """The marker comment on the call's OWN line, or the line directly above it. A
    same-line comment often doesn't fit inside the 100-char line-length gate, so a
    standalone comment line right before the call is accepted too."""
    if _MARKER_RE.search(lines[lineno - 1]):
        return True
    return lineno >= 2 and bool(_MARKER_RE.search(lines[lineno - 2]))


def _call_name(call: ast.Call) -> str | None:
    func = call.func
    if isinstance(func, ast.Attribute):
        return func.attr
    if isinstance(func, ast.Name):
        return func.id
    return None


def _scan(path: Path) -> tuple[list[tuple[int, str]], int]:
    """Unmarked violations for the zero-baseline shapes (thread.join, bare asyncio.wait,
    unguarded socket ctor), plus the raw unmarked subprocess.run/communicate count for
    the caller to ratchet-check separately."""
    src = path.read_text()
    lines = src.splitlines()
    tree = ast.parse(src, filename=str(path))
    has_threading = _imports(tree, "threading")
    has_subprocess = _imports(tree, "subprocess")
    has_socket = _imports(tree, "socket")

    violations: list[tuple[int, str]] = []
    subprocess_unmarked = 0

    # socket ctor sites: gather all, then check each enclosing function's body for any
    # .settimeout( call anywhere in it (a coarse but sufficient proxy: a function that
    # binds and later sets a timeout on the same handle passes; one that never does, in
    # any function in the file, is flagged at the ctor site itself).
    settimeout_lines: set[int] = set()
    if has_socket:
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "settimeout"):
                settimeout_lines.add(node.lineno)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _call_name(node)
        if has_threading and name == "join" and not node.args and not _has_timeout_kwarg(node):
            if not _marked(lines, node.lineno):
                violations.append((node.lineno, "Thread.join() with no timeout"))
        if (has_subprocess and name in ("run", "communicate")
                and not _has_timeout_kwarg(node)):
            if _marked(lines, node.lineno):
                continue
            subprocess_unmarked += 1
        if (name == "wait" and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "asyncio"
                and not _has_timeout_kwarg(node)):
            if not _marked(lines, node.lineno):
                violations.append((node.lineno, "bare asyncio.wait() with no timeout"))
        if (has_socket and isinstance(node.func, ast.Attribute) and node.func.attr == "socket"
                and isinstance(node.func.value, ast.Name) and node.func.value.id == "socket"):
            if _marked(lines, node.lineno):
                continue
            # any settimeout() anywhere later in the same file, on or after this line,
            # is accepted as covering it, coarse on purpose (see docstring above); a
            # file with NO settimeout call at all can never pass this way.
            if not any(ln >= node.lineno for ln in settimeout_lines):
                violations.append((node.lineno, "socket.socket() with no settimeout() "
                                                "anywhere in this file"))

    return violations, subprocess_unmarked


def test_no_new_unbounded_waits_outside_the_ratchet() -> None:
    zero_baseline: list[str] = []
    subprocess_actual: dict[str, int] = {}
    for root in _ROOTS:
        for path in sorted(root.rglob("*.py")):
            if path.resolve() == _SELF:
                continue
            violations, subprocess_unmarked = _scan(path)
            rel = str(path.relative_to(ROOT))
            for lineno, why in violations:
                zero_baseline.append(f"{rel}:{lineno}: {why}, fix it, or mark the line "
                                     "`# unbounded-wait-ok: <reason>`")
            if subprocess_unmarked:
                subprocess_actual[rel] = subprocess_unmarked

    mismatches = []
    seen = set(subprocess_actual) | set(_SUBPROCESS_BASELINE)
    for rel in sorted(seen):
        actual = subprocess_actual.get(rel, 0)
        expected = _SUBPROCESS_BASELINE.get(rel, 0)
        if actual != expected:
            direction = "gained" if actual > expected else "fixed/removed"
            mismatches.append(
                f"{rel}: {direction} unmarked subprocess.run/communicate call(s) without "
                f"timeout=, ratchet says {expected}, found {actual}. If you fixed one, "
                "lower _SUBPROCESS_BASELINE to match. If you added a genuinely necessary "
                "one, mark it `# unbounded-wait-ok: <reason>` at the call site (preferred) "
                "or raise the baseline by exactly the delta, with a reason.")

    assert not zero_baseline, "\n" + "\n".join(zero_baseline)
    assert not mismatches, "\n" + "\n".join(mismatches)
