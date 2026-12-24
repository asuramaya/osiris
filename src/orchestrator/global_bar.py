"""The bar at the bottom of every page: what is happening across everything, in a few numbers.

One small read, `read_global`, built from separate parts. Each part is read on its own, with its
own time limit, and says in plain words when it could not be read ({"error": "..."}), so a part that
fails never hides the others and never shows a made-up number. Nothing here writes."""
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


async def agents_part() -> dict[str, Any]:
    """How many agents are working and how many are idle, from Claude Code's own list."""
    from src.orchestrator.trigger import HarnessListUnreadable, _claude_agents_json_strict

    try:
        listed = await _claude_agents_json_strict()
    except HarnessListUnreadable:
        return {"error": "Claude Code's list of running agents could not be read."}
    working = sum(1 for r in listed if r.get("status") == "busy")
    return {"working": working, "idle": len(listed) - working, "total": len(listed)}


async def needs_you_part(home: dict[str, Any]) -> dict[str, Any]:
    """The number Home shows as needing the operator: the same list, so the same count."""
    items = home.get("needs_you")
    if not isinstance(items, list):
        return {"error": "The list of what needs you could not be read."}
    return {"count": len(items), "older_requests": int(home.get("older_requests") or 0)}


async def unread_part(pool: asyncpg.Pool) -> dict[str, Any]:
    """Letters waiting for the operator, counted as the desk counts them."""
    from src.orchestrator.mailbox import OPERATOR_ADDR

    n = await pool.fetchval(
        "SELECT count(*) FROM fleet_messages m WHERE m.to_project=$1 AND m.read_at IS NULL "
        "AND NOT EXISTS (SELECT 1 FROM message_recipients r WHERE r.message_id=m.id "
        "  AND r.agent_id=$1 AND r.read_at IS NOT NULL)", OPERATOR_ADDR)
    return {"count": int(n or 0)}


def plan_part(renders: Path | None = None, now: float | None = None) -> dict[str, Any]:
    """The plan's 5 hour and 7 day use, from the newest status line any session drew. `resets`
    is when each window starts over; it is None when the line did not carry it."""
    from src.orchestrator import agent_status

    folder = renders or agent_status.RENDERS
    now = now or time.time()
    try:
        files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:40]
    except OSError:
        return {"error": "The plan's use is not being recorded on this computer."}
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
        return {"error": "No session has reported the plan's use yet."}
    if now - newest["at"] > LIMITS_FRESH:
        return {"error": "The plan's use was last reported hours ago, so it is not shown.",
                "at": _iso(newest["at"])}

    def one(used: int | None, key: str) -> dict[str, Any]:
        reset = (newest["resets"].get(key) or {}).get("resets_at") if newest else None
        return {"used_percent": used, "resets_at": _iso(float(reset)) if isinstance(
            reset, int | float) and reset > 0 else None}

    return {"five_hour": one(newest["five_hour"], "five_hour"),
            "seven_day": one(newest["seven_day"], "seven_day"), "at": _iso(newest["at"])}


def backup_part(vault: Path | None = None, now: datetime | None = None) -> dict[str, Any]:
    """The newest graph dump in the vault, its age, and whether it is late."""
    from src.orchestrator.compositions import _backup_vault_path

    now = now or datetime.now(UTC)
    folder = vault or _backup_vault_path({})
    try:
        dumps = [p for p in folder.iterdir() if _DUMP.match(p.name)]
    except OSError:
        return {"error": "The backup folder could not be read."}
    if not dumps:
        return {"state": "none", "last": None, "age_seconds": None,
                "text": "There is no backup yet."}
    newest = max(dumps, key=lambda p: p.stat().st_mtime)
    at = datetime.fromtimestamp(newest.stat().st_mtime, UTC)
    late = now - at > DUMP_LATE_AFTER
    return {"state": "late" if late else "ok", "last": at.isoformat(),
            "age_seconds": _age(at, now)}


async def offload_part(pool: asyncpg.Pool, now: datetime | None = None) -> dict[str, Any]:
    """The last copy sent off this computer: when it last succeeded, and whether it is late. A copy
    skipped only because this computer is away from home is said so, not called a failure."""
    from src.orchestrator.backup_settings import get_backup_settings
    from src.orchestrator.nas_first_offload import pick_target
    from src.orchestrator.offload_runner import offload_receipts

    now = now or datetime.now(UTC)
    target, why = pick_target((await get_backup_settings(pool)).get("offload_targets") or [], None)
    if target is None:
        return {"state": "none", "text": f"No place to copy to: {why}"}
    receipt = offload_receipts().get(str(target.get("name"))) or {}
    last = _when(receipt.get("last_successful_offload"))
    skipped = receipt.get("last_skip_reason")
    state = ("none" if last is None else "late" if now - last > OFFLOAD_LATE_AFTER else "ok")
    out: dict[str, Any] = {
        "state": state, "name": str(target.get("name")),
        "last": last.isoformat() if last else None, "age_seconds": _age(last, now)}
    if skipped and receipt.get("skipped_since"):
        out["skipped"] = str(skipped)
        out["skipped_since"] = receipt.get("skipped_since")
    return out


async def services_part() -> dict[str, Any]:
    """Osiris's own long-running services that are not running now, or whose last run failed."""
    try:
        proc = await asyncio.create_subprocess_exec(
            "systemctl", "--user", "show", "--no-pager", "-p", "Id,Type,ActiveState,Result",
            "osiris-*.service", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), timeout=PART_LIMIT - 1)
    except (OSError, TimeoutError):
        return {"error": "The list of Osiris's services could not be read."}
    down: list[dict[str, str]] = []
    total = 0
    for block in out.decode(errors="replace").split("\n\n"):
        fields = dict(line.split("=", 1) for line in block.splitlines() if "=" in line)
        unit = fields.get("Id", "")
        if not unit:
            continue
        total += 1
        oneshot = fields.get("Type") == "oneshot"
        failed = fields.get("ActiveState") == "failed" or fields.get("Result") not in (
            None, "", "success")
        if failed or (not oneshot and fields.get("ActiveState") != "active"):
            down.append({"unit": unit.removesuffix(".service").removeprefix("osiris-"),
                         "state": "failed" if failed else fields.get("ActiveState", "unknown")})
    return {"down": down, "checked": total}


# ---- the whole bar -----------------------------------------------------------------------------


async def _guard(part: Part) -> dict[str, Any]:
    try:
        return await asyncio.wait_for(part(), timeout=PART_LIMIT)
    except TimeoutError:
        return {"error": "This was too slow to read just now."}
    except Exception:  # noqa: BLE001 - one part failing must never hide the others
        return {"error": "This could not be read."}


async def read_global(
    pool: asyncpg.Pool, *, home: Callable[[], Awaitable[dict[str, Any]]],
    now: datetime | None = None,
) -> dict[str, Any]:
    """Every part of the bar, each on its own: {agents, needs_you, unread, plan, backup,
    offload, services, now}. `home` is Home's own read (shared through the warm cache), so the
    number that needs the operator is the number Home shows."""
    now = now or datetime.now(UTC)

    async def needs() -> dict[str, Any]:
        return await needs_you_part(await home())

    async def sync(fn: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        return await asyncio.to_thread(fn)

    parts = await asyncio.gather(
        _guard(agents_part), _guard(needs), _guard(lambda: unread_part(pool)),
        _guard(lambda: sync(plan_part)), _guard(lambda: sync(lambda: backup_part(now=now))),
        _guard(lambda: offload_part(pool, now)), _guard(services_part))
    names = ("agents", "needs_you", "unread", "plan", "backup", "offload", "services")
    return {**dict(zip(names, parts, strict=True)), "now": now.isoformat()}

