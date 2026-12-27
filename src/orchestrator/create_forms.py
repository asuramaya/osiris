"""The console's New agent and New project forms: a preview before the button, then the same
write `osiris new` and `osiris create-project` make.

Nothing here writes on its own. A preview only works out what would happen (the folders, in
plain words) and refuses what the write would refuse; the create calls go through
`mintseat.found_seat` and `project_identity.create_project`, exactly as the commands do, and
hand back whatever refusal the server gives, word for word. The functions that write take the
write as an argument so a test can pass a fake and create nothing."""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

import asyncpg

ACTOR = "console"  # the same hand `osiris new` and `osiris create-project` write as
_HANDLE = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,38}$")

Found = Callable[..., Awaitable[dict[str, Any]]]
Declare = Callable[..., Awaitable[dict[str, Any]]]


def _home() -> Path:
    return Path.home()


def agent_folders(handle: str, path: str | None) -> tuple[Path, Path]:
    """The folder the agent works in, and the folder holding its identity. The first is the one
    named, or ~/code/<name>; the second is where every agent's is,
    ~/.osiris/seats/<name>."""
    from src.orchestrator.offices import _default_office_root

    name = handle.strip().lower()
    work = Path(path).expanduser() if path and path.strip() else _home() / "code" / name
    return work, _default_office_root() / name


def plan_agent(handle: str, path: str | None, project: str | None) -> dict[str, Any]:
    """What creating this agent would do, or why it cannot be asked for. Writes nothing."""
    name = (handle or "").strip()
    if not name:
        return {"ok": False, "detail": "An agent needs a name."}
    if not _HANDLE.match(name):
        return {"ok": False, "detail": "A name starts with a letter and may use letters, digits, "
                                       "dashes and underscores, up to 39 characters."}
    work, office = agent_folders(name, path)
    if not work.is_absolute() or ".." in work.parts:
        return {"ok": False, "detail": "Give the work folder in full, starting with / or ~/."}
    exists = work.exists()
    if exists and not work.is_dir():
        return {"ok": False, "detail": f"{work} is a file, not a folder."}
    where = (f"{work} already exists and will be used as it is" if exists
             else f"{work} will be created")
    return {"ok": True, "folder": str(work), "identity_folder": str(office),
            "folder_exists": exists, "project": (project or "").strip() or None,
            "detail": (f"This adds an agent called {name.capitalize()} that answers to nobody. "
                       f"Its work folder: {where}. Its identity folder: {office} will be created. "
                       "It is not started; start it from the list afterwards.")}


async def check_agent(
    pool: asyncpg.Pool, handle: str, path: str | None, project: str | None,
) -> dict[str, Any]:
    """The plan, and a refusal when the name is taken: the write below would otherwise change that
    agent and its folder, which a form called New agent must never do."""
    from src.orchestrator.home_start import _seat_id

    plan = plan_agent(handle, path, project)
    if plan["ok"] and await _seat_id(pool, handle):
        return {"ok": False, "detail": "There is already an agent with that name."}
    return plan


async def create_agent(
    pool: asyncpg.Pool, handle: str, path: str | None, project: str | None, *,
    model: str | None = None, found: Found | None = None,
) -> dict[str, Any]:
    """The same write as `osiris new`. A refusal comes back as the server worded it."""
    plan = await check_agent(pool, handle, path, project)
    if not plan["ok"]:
        return plan
    from src.actions.core import Actions
    from src.orchestrator.mintseat import found_seat

    write: Found = found or found_seat

    kwargs: dict[str, Any] = {"intended_model": model} if model else {}
    out = await write(Actions(pool), handle=handle.strip(), path=plan["folder"],
                      project=(project or "").strip() or None, actor=ACTOR, **kwargs)
    if "error" in out:
        return {"ok": False, "detail": str(out["error"])}
    verb = "Added" if out.get("seat_minted", True) else "Found the existing"
    return {"ok": True, "folder": plan["folder"], "identity_folder": plan["identity_folder"],
            "detail": f"{verb} agent {handle.strip().capitalize()}. Its work folder is "
                      f"{plan['folder']}. Start it from the list when you want it to run."}


def plan_project(name: str, because: str) -> dict[str, Any]:
    """What declaring this project would do, or why it cannot be asked for. Writes nothing."""
    from src.orchestrator.capture import _validate_repo_name

    pname = (name or "").strip()
    if not pname:
        return {"ok": False, "detail": "A project needs a name."}
    if not (because or "").strip():
        return {"ok": False, "detail": "Say why this project is being added, in a sentence."}
    try:
        _validate_repo_name(pname, name)
    except Exception as exc:  # noqa: BLE001 - the refusal is shown as the server words it
        return {"ok": False, "detail": str(exc)}
    return {"ok": True, "folder": None,
            "detail": f"This declares a project called {pname}. No folder is created; agents "
                      "keep working in their own folders, and work and messages can be filed "
                      "under this name."}


async def create_project_form(
    pool: asyncpg.Pool, name: str, because: str, *, declare: Declare | None = None,
) -> dict[str, Any]:
    """The same write as `osiris create-project`. A refusal comes back as the server worded it."""
    plan = plan_project(name, because)
    if not plan["ok"]:
        return plan
    from src.actions.core import Actions
    from src.orchestrator.project_identity import create_project

    write: Declare = declare or create_project
    out = await write(Actions(pool), name=name.strip(), because=because.strip(), actor=ACTOR)
    if "error" in out:
        return {"ok": False, "detail": str(out["error"])}
    return {"ok": True, "folder": None,
            "detail": f"Added the project {name.strip()}. It is in the table of Global now, "
                      "and stands in the list at the left once a program works in it."}
