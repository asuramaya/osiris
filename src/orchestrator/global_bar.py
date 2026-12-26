"""The bar at the bottom of every page: what is happening across everything, in a few numbers.

One small read, `read_global`, built from separate parts. Each part is read on its own, with its
own time limit. A part that cannot be read is left out and named in `unreadable`, so the bar says
"could not be read" and never shows a made-up number, and one failing never hides the others.
Anything that must always be seen is also named in `problems`, in a plain sentence. Nothing here
writes."""
from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import asyncpg

PART_LIMIT = 4.0              # seconds one part may take before it says it is slow
NEEDS_LIMIT = 12.0           # the needs part reads all open work: a cold start needs longer
DUMP_LATE_AFTER = timedelta(hours=36)    # the dump is daily; later than this is late
OFFLOAD_LATE_AFTER = timedelta(days=2)   # the copy off this computer runs every 15 minutes at home
LIMITS_FRESH = 3 * 3600.0                # a plan-use reading older than this is not shown as now
_DUMP = re.compile(r"^osiris-\d{8}-\d{6}\.dump$")

Part = Callable[[], Awaitable[dict[str, Any]]]


def _iso(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, UTC).isoformat() if ts else None


def _age(then: datetime | None, now: datetime) -> int | None:
    return max(0, int((now - then).total_seconds())) if then else None


def _when(value: Any) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


# ---- the parts ---------------------------------------------------------------------------------
# Each returns its data, or raises `Unreadable`.


class Absent(Exception):
    """This installation never had this part (no plan reports, no backup folder, nowhere to copy).
    Not a fault, so it is neither an error nor "could not be read": the bar leaves it out."""


class Unreadable(Exception):
    """A part could not be read just now; the bar says so instead of showing a number."""


def _hours(seconds: int | None) -> str:
    if seconds is None:
        return "a long time"
    if seconds < 3600 * 48:
        return f"{max(1, round(seconds / 3600))} hours"
    return f"{round(seconds / 86400)} days"


async def agents_part(
    list_sessions: Callable[[], Awaitable[list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """How many agents are working and how many are idle, from Claude Code's own list."""
    from src.orchestrator.trigger import HarnessListUnreadable, _claude_agents_json_strict

    try:
        listed = await (list_sessions or _claude_agents_json_strict)()
    except HarnessListUnreadable as exc:
        raise Unreadable("Claude Code's list of running agents could not be read.") from exc
    working = sum(1 for r in listed if r.get("status") == "busy")
    return {"working": working, "idle": len(listed) - working}


async def needs_you_part(needs: Callable[[], Awaitable[dict[str, Any]]]) -> int:
    """The one number every page shows for "needs you" (needs.needs_count)."""
    from src.orchestrator.needs import needs_count

    try:
        return needs_count(await needs())
    except (KeyError, TypeError) as exc:
        raise Unreadable("The list of what needs you could not be read.") from exc


async def unread_part(pool: asyncpg.Pool) -> int:
    """Exchanges waiting for the operator, counted as Mail counts them (messages.unread_count): one
    meaning of "unread" for the bar, the For you tab and the Mail heading."""
    from src.orchestrator import messages

    return await messages.unread_count(pool)


def plan_part(renders: Path | None = None, now: float | None = None,
              absent_ok: bool = False) -> dict[str, Any]:
    """The plan's 5 hour and 7 day use (whole percent) and when each window starts over (ISO, or
    None when the status line did not carry it), from the newest line any session drew. A reading
    older than a few hours is not shown as current."""
    from src.orchestrator import agent_status

    folder = renders or agent_status.RENDERS
    now = now or time.time()
    try:
        files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:40]
    except FileNotFoundError as exc:
        if absent_ok:   # only where the plan was never reported from; else it is said
            raise Absent("no plan reports here") from exc
        raise Unreadable("The plan's use is not being recorded on this computer.") from exc
    except OSError as exc:
        raise Unreadable("The plan's use is not being recorded on this computer.") from exc
    if not files and absent_ok:
        raise Absent("no plan reports here")
    newest: dict[str, Any] | None = None
    for path in files:
        try:
            kept = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        line = agent_status.status_line(path.stem, folder)
        if not line or line["five_hour"] is None:
            continue
        if newest is None or line["at"] > newest["at"]:
            newest = {**line, "resets": kept.get("limits") or {}}
    if newest is None:
        raise Unreadable("No session has reported the plan's use yet.")
    if now - newest["at"] > LIMITS_FRESH:
        raise Unreadable("The plan's use was last reported hours ago, so it is not shown.")

    def reset(key: str) -> str | None:
        value = (newest["resets"].get(key) or {}).get("resets_at") if newest else None
        return _iso(float(value)) if isinstance(value, int | float) and value > 0 else None

    return {"five_hour": newest["five_hour"], "seven_day": newest["seven_day"],
            "five_hour_resets": reset("five_hour"), "seven_day_resets": reset("seven_day")}


def backup_part(vault: Path | None = None, now: datetime | None = None,
                absent_ok: bool = False) -> dict[str, Any]:
    """The newest graph dump in the vault: {last_ok, late, detail}."""
    from src.orchestrator.compositions import _backup_vault_path

    now = now or datetime.now(UTC)
    folder = vault or _backup_vault_path({})
    try:
        dumps = [p for p in folder.iterdir() if _DUMP.match(p.name)]
    except FileNotFoundError as exc:
        if absent_ok:   # only where no copy was ever made; else the disk may be gone
            raise Absent("no backup folder here") from exc
        raise Unreadable("The backup folder could not be read.") from exc
    except OSError as exc:
        raise Unreadable("The backup folder could not be read.") from exc
    if not dumps:
        return {"last_ok": None, "late": True, "detail": "There is no backup yet."}
    at = datetime.fromtimestamp(max(p.stat().st_mtime for p in dumps), UTC)
    late = now - at > DUMP_LATE_AFTER
    return {"last_ok": at.isoformat(), "late": late,
            "detail": f"The newest backup is {_hours(_age(at, now))} old." if late else ""}


async def offload_part(pool: asyncpg.Pool, now: datetime | None = None,
                       absent_ok: bool = False) -> dict[str, Any]:
    """The last copy sent off this computer: {last_ok, late, detail}. A copy that was skipped only
    because this computer is away from home says so, not that it failed."""
    from src.orchestrator.backup_settings import get_backup_settings
    from src.orchestrator.nas_first_offload import pick_target
    from src.orchestrator.offload_runner import offload_receipts

    now = now or datetime.now(UTC)
    targets = (await get_backup_settings(pool)).get("offload_targets") or []
    if not targets and absent_ok:
        raise Absent("nowhere to copy to was ever set up")
    target, why = pick_target(targets, None)
    if target is None:
        return {"last_ok": None, "late": True, "detail": f"There is nowhere to copy to: {why}"}
    receipt = offload_receipts().get(str(target.get("name"))) or {}
    # the same moment the Backups page calls its newest copy
    last = _when(receipt.get("last_backup_end") or receipt.get("last_successful_offload"))
    late = last is None or now - last > OFFLOAD_LATE_AFTER
    away = bool(receipt.get("last_skip_reason") and receipt.get("skipped_since"))
    detail = ""
    if late:
        detail = ("Nothing has been copied off this computer yet." if last is None else
                  f"The last copy off this computer is {_hours(_age(last, now))} old.")
        if away:
            detail += " This computer is away from home."
    return {"last_ok": last.isoformat() if last else None, "late": late, "detail": detail}


def newest_copy(dump: dict[str, Any], offload: dict[str, Any], now: datetime) -> dict[str, Any]:
    """The newest copy of either kind; late only if even that is older than a daily dump may be."""
    times = [t for t in (_when(dump.get("last_ok")), _when(offload.get("last_ok"))) if t]
    if not times:
        return dump
    at = max(times)
    late = now - at > DUMP_LATE_AFTER
    return {"last_ok": at.isoformat(), "late": late,
            "detail": f"The newest backup is {_hours(_age(at, now))} old." if late else ""}


def _units_this_install_made(home: Path | None = None) -> set[str] | None:
    """On an install made by `osiris setup`, the only services that are this install's are the
    ones setup recorded for autostart (none when autostart is off); another osiris-* unit on the
    machine is somebody else's. None where setup.json is missing (the operator's own machine):
    every osiris-* unit counts."""
    import json

    path = (home or Path.home()) / ".local" / "state" / "osiris" / "setup.json"
    try:
        rec = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    boot = rec.get("autostart") if isinstance(rec, dict) else None
    units = boot.get("units", []) if isinstance(boot, dict) else []
    return {str(u).removesuffix(".service") for u in units}


async def services_part() -> list[dict[str, str]]:
    """Osiris's own long-running services that are not running, or whose last run failed, each as a
    plain sentence."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "systemctl", "--user", "show", "--no-pager", "-p", "Id,Type,ActiveState,Result",
            "osiris-*.service", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=PART_LIMIT - 1)
    except (OSError, TimeoutError) as exc:
        raise Unreadable("The list of Osiris's services could not be read.") from exc
    down: list[dict[str, str]] = []
    mine = _units_this_install_made()
    for block in out.decode(errors="replace").split("\n\n"):
        fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        unit = fields.get("Id", "").removesuffix(".service")
        if not unit or (mine is not None and unit not in mine):
            continue
        name = unit.removeprefix("osiris-").replace("-", " ")
        failed = fields.get("ActiveState") == "failed" or fields.get("Result") not in (
            None, "", "success")
        if failed:
            down.append({"key": f"service:{unit}", "words": f"The {name} service has failed."})
        elif fields.get("Type") != "oneshot" and fields.get("ActiveState") != "active":
            down.append({"key": f"service:{unit}", "words": f"The {name} service is not running."})
    return down


# ---- the whole bar -----------------------------------------------------------------------------


async def never_set_up(pool: asyncpg.Pool) -> bool:
    """True only where plan, backup and a place to copy to were never set up: no seat was ever held
    and there is no sign of an earlier copy. Anywhere else a missing folder or an empty list of
    places is a fault and is said, as before."""
    try:
        if await pool.fetchval("SELECT EXISTS (SELECT 1 FROM links WHERE type='holds')"):
            return False
    except Exception:  # noqa: BLE001 - when it cannot be told, say what is wrong rather than nothing
        return False
    return not (Path.home() / ".local" / "state" / "osiris" / "last_copy.json").exists()


async def read_global(
    pool: asyncpg.Pool, *, needs: Callable[[], Awaitable[dict[str, Any]]],
    now: datetime | None = None,
    list_sessions: Callable[[], Awaitable[list[dict[str, Any]]]] | None = None,
) -> dict[str, Any]:
    """Every part of the bar, each on its own. A part that cannot be read (or is too slow) is left
    out and named in `unreadable`; `problems` holds what must always be seen (a service down, a
    backup or copy that is late), each a plain sentence. `needs` is the shared read behind the
    "needs you" number (needs.read_needs)."""
    now = now or datetime.now(UTC)

    async def sync(fn: Callable[[], Any]) -> Any:
        return await asyncio.to_thread(fn)

    async def run(part: Callable[[], Awaitable[Any]], limit: float | None = None) -> Any:
        try:
            wait = PART_LIMIT if limit is None else limit
            return await asyncio.wait_for(part(), timeout=wait)
        except Absent:
            return _ABSENT
        except (Unreadable, TimeoutError):
            return _UNREAD
        except Exception:  # noqa: BLE001 - one part failing must never hide the others
            return _UNREAD

    fresh = await never_set_up(pool)
    names = ("agents", "needs_you", "unread", "plan", "backup", "offload", "services")
    results = await asyncio.gather(
        run(lambda: agents_part(list_sessions)), run(lambda: needs_you_part(needs), NEEDS_LIMIT),
        run(lambda: unread_part(pool)),
        run(lambda: sync(lambda: plan_part(absent_ok=fresh))),
        run(lambda: sync(lambda: backup_part(now=now, absent_ok=fresh))),
        run(lambda: offload_part(pool, now, absent_ok=fresh)), run(services_part))
    got = dict(zip(names, results, strict=True))
    out: dict[str, Any] = {}
    unreadable = [n for n in names if got[n] is _UNREAD]
    absent = [n for n in names if got[n] is _ABSENT]
    if got["agents"] is not _UNREAD:
        out.update(got["agents"])
    for key in ("needs_you", "unread", "plan", "backup", "offload"):
        if got[key] is not _UNREAD and got[key] is not _ABSENT:
            out[key] = got[key]
    # One "backup" for the bar: the newest copy that counts, the same one the Backups page calls its
    # newest copy. That is the later of the last full copy of the database in the vault and the last
    # copy sent off this computer (which runs every 15 minutes).
    if all(got[k] is not _UNREAD and got[k] is not _ABSENT for k in ("backup", "offload")):
        got["backup"] = out["backup"] = newest_copy(got["backup"], got["offload"], now)
    down = got["services"]
    problems: list[dict[str, str]] = [] if down is _UNREAD or down is _ABSENT else list(down)
    for key, part in (("backup", got["backup"]), ("offload", got["offload"])):
        if part is not _UNREAD and part is not _ABSENT and part["late"]:
            problems.append({"key": key, "words": part["detail"] or "This is late."})
    try:   # no seats: say how many programs wrote lately (Claude Code's own list knows only itself)
        if not await pool.fetchval("SELECT EXISTS (SELECT 1 FROM links WHERE type='holds')"):
            from src.orchestrator.first_day import programs_recent

            out["programs_recent"] = await programs_recent(pool)
    except Exception:  # noqa: BLE001 - a part that cannot be read is left out, never the others
        pass
    out["problems"] = problems
    out["unreadable"] = unreadable
    out["absent"] = absent
    out["now"] = now.isoformat()
    return out


_UNREAD: Any = object()
_ABSENT: Any = object()
