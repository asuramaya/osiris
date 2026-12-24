"""Which seat workspaces the harness does not trust yet.

`claude --bg` refuses a directory the user has not trusted ("Workspace not trusted. Run
`claude` in <dir> once and accept the trust prompt, then retry.") and a seat launched
there never exists. The harness keeps that choice in `~/.claude.json` under
`projects[<path>].hasTrustDialogAccepted`.

The rule, measured on the installed harness with fresh directories under a trusted
`/home/asuramaya/code` (entries read before and after; the harness wrote none):

  * a directory that is NOT inside a git repository is trusted when it or ANY ancestor has
    `hasTrustDialogAccepted: true` (plain dir, dir with `.claude/settings.local.json`, dir
    with a `.osiris` pin: all accepted);
  * a directory inside a git repository is judged by the REPOSITORY, not its ancestors: a
    fresh `git init` directory under the same trusted parent was REFUSED, and so was the same
    plus `.claude/worktrees` and a pin. A repository is trusted by its own entry (or the
    directory's own); a linked worktree (`.git` is a file) is trusted through its main
    repository's entry, so a worktree with no entry of its own is accepted when the main
    repo is trusted, as is any subdirectory of a trusted worktree.

An earlier version of this module applied the first rule to every directory, so it called
`/home/asuramaya/code/handlingtheloop` (a git repository with no entry of its own) trusted
while the harness refused it.

Trust is the operator's to grant: by running `claude` once in the directory and accepting the
prompt, or with the console's "Trust this folder" button (`grant`), which shows the folder and what
it brings first. Osiris never grants it by itself, and never for more than the one folder shown.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import asyncpg


def load_projects(home: Path | None = None) -> dict[str, Any] | None:
    """The `projects` table of `~/.claude.json`, or None when it cannot be read: an
    unreadable config is "unknown", never an accusation that every directory is untrusted."""
    try:
        data = json.loads(((home or Path.home()) / ".claude.json").read_text())
    except (OSError, ValueError):
        return None
    projects = data.get("projects") if isinstance(data, dict) else None
    return projects if isinstance(projects, dict) else None


def _git_roots(path: Path) -> list[Path] | None:
    """The git repository roots that govern `path`, or None when it is not inside one: the
    nearest directory holding `.git`, and, when that `.git` is a FILE (a linked worktree),
    the main repository's root as well. An unreadable worktree pointer counts as the
    worktree root alone."""
    for cand in (path, *path.parents):
        marker = cand / ".git"
        if marker.is_dir():
            return [cand]
        if marker.is_file():
            roots = [cand]
            try:
                text = marker.read_text()
                gitdir = Path(text.split("gitdir:", 1)[1].strip().splitlines()[0])
                common = (gitdir / (gitdir / "commondir").read_text().strip()).resolve()
                if common.name == ".git":
                    roots.append(common.parent)
            except (OSError, IndexError, ValueError):
                pass
            return roots
    return None


def is_trusted(path: str, projects: dict[str, Any]) -> bool:
    """Whether the harness accepts `path` (see the module docstring for the measured rule):
    inside a git repository, only the repository's own root (or the path itself) counts;
    outside one, the path or any ancestor."""

    def accepted(candidate: Path) -> bool:
        entry = projects.get(str(candidate))
        return isinstance(entry, dict) and entry.get("hasTrustDialogAccepted") is True

    here = Path(path)
    roots = _git_roots(here)
    if roots is not None:
        return accepted(here) or any(accepted(r) for r in roots)
    return any(accepted(c) for c in (here, *here.parents))


_READ_IT: Any = object()


def untrusted_dirs(
    paths: Sequence[str | None], home: Path | None = None, *, projects: Any = _READ_IT,
) -> list[str]:
    """The directories among `paths` that exist but are not trusted, each once, in order.
    Empty when the config cannot be read. A directory that does not exist is a different
    problem with its own message and is skipped here. A caller checking many seats reads the
    config once with `load_projects()` and passes the table (or None) as `projects`: the file
    is 450 KB and parsing it per seat was most of a roster's CPU."""
    if projects is _READ_IT:
        projects = load_projects(home)
    if projects is None:
        return []
    out: list[str] = []
    for p in paths:
        if p and p not in out and Path(p).is_dir() and not is_trusted(p, projects):
            out.append(p)
    return out


def hint(directory: str) -> str:
    return f"workspace not trusted: run claude once in {directory}"


async def governing_seat_dirs(pool: asyncpg.Pool, project_oid: Any) -> list[str]:
    """The office and code tree of every active seat that governs this project."""
    from src.orchestrator.seats import seat_facts

    rows = await pool.fetch(
        "SELECT s.canonical FROM links l JOIN objects s ON s.id=l.from_id "
        "WHERE l.to_id=$1 AND l.type='governs' AND s.type='Seat' AND s.status='active' "
        "AND (l.valid_until IS NULL OR l.valid_until > now())", project_oid)
    dirs: list[str] = []
    for r in rows:
        facts = await seat_facts(pool, r["canonical"])
        dirs += [str(d) for d in (facts.get("tree_cwd"), facts.get("anchor_cwd")) if d]
    return dirs


def what_it_brings(directory: str) -> list[str]:
    """What the folder itself holds that trusting it lets Claude Code use, in plain words."""
    here, out = Path(directory), []
    hooks = permits = False
    for name in ("settings.json", "settings.local.json"):
        try:
            found = json.loads((here / ".claude" / name).read_text())
        except (OSError, ValueError):
            continue
        if isinstance(found, dict):
            hooks = hooks or bool(found.get("hooks"))
            allowed = found.get("permissions")
            permits = permits or bool(isinstance(allowed, dict) and allowed.get("allow"))
    if hooks:
        out.append("commands that run by themselves")
    if permits:
        out.append("actions it allows without asking")
    try:
        servers = json.loads((here / ".mcp.json").read_text()).get("mcpServers") or {}
        if servers:
            out.append("tool servers: " + ", ".join(sorted(map(str, servers))[:6]))
    except (OSError, ValueError, AttributeError, TypeError):
        pass
    return out


async def seat_dirs(pool: asyncpg.Pool, seat: str) -> list[str]:
    """The folders that belong to this seat: its own office and its code tree."""
    from src.orchestrator.seats import seat_facts

    facts = await seat_facts(pool, seat)
    return list(dict.fromkeys(str(d) for d in (
        facts.get("tree_cwd"), facts.get("anchor_cwd")) if d))


_LOCK_TRIES = 30


def grant(directory: str, home: Path | None = None) -> None:
    """Record that the operator trusts this one folder, as accepting Claude Code's own question
    does. Raises OSError or ValueError when it could not be done, and then nothing has changed.

    `~/.claude.json` belongs to Claude Code, whose running sessions rewrite it often. So: its lock
    is taken, everything else in the file is kept, the file is replaced whole, and if it changed
    between the read and the replace the change is read again instead of being overwritten."""
    here, base = Path(directory), home or Path.home()
    if not here.is_absolute() or not here.is_dir() or here in (base, *base.parents):
        raise ValueError("That folder cannot be trusted from here.")
    path, lock = base / ".claude.json", base / ".claude.json.lock"
    for _ in range(_LOCK_TRIES):
        try:
            lock.mkdir()
            break
        except FileExistsError:
            time.sleep(0.1)
    else:
        raise OSError("Claude Code is using its settings file. Try again in a moment.")
    try:
        for _ in range(5):
            before = path.stat()
            data = json.loads(path.read_text())
            if not isinstance(data, dict) or not isinstance(data.setdefault("projects", {}), dict):
                raise ValueError("Claude Code's settings file is not in the form expected.")
            entry = data["projects"].setdefault(str(here), {})
            entry["hasTrustDialogAccepted"] = True
            handle, name = tempfile.mkstemp(dir=base, prefix=".claude.json.osiris-")
            try:
                with os.fdopen(handle, "w") as fh:
                    json.dump(data, fh, indent=2, ensure_ascii=False)
                os.chmod(name, before.st_mode & 0o777)
                now = path.stat()
                if (now.st_mtime_ns, now.st_ino) == (before.st_mtime_ns, before.st_ino):
                    os.replace(name, path)
                    return
            finally:
                Path(name).unlink(missing_ok=True)
        raise OSError("Claude Code keeps changing its settings file. Try again in a moment.")
    finally:
        lock.rmdir()
