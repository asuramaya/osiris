"""What each setting is called and what it does, in the words the Settings page shows.

The registry says how a value is stored and checked; this says it to a person. Every key in the
registry must be here (tests/test_settings_words.py), so a new setting cannot appear as a code
name. `seldom` marks what almost nobody should touch: the page folds those away."""
from __future__ import annotations

from dataclasses import dataclass

GROUPS: tuple[tuple[str, str, str], ...] = (
    ("agents", "Agents and mail", "When mail may wake an agent, and how often."),
    ("jobs", "Background jobs", "What Osiris does by itself on a schedule."),
    ("filing", "Filing suggestions", "How many suggestions you are asked to judge."),
    ("storage", "Keeping copies", "How much is kept, when copies are made, and when you are "
     "warned. The copies themselves, and the places they go, are on the Backups page."),
    ("map", "Map", "How the map is laid out."),
    ("keys", "Outside services", "Keys for services Osiris reads from."),
    ("services", "Programs of Osiris",
     "Memory, connections and addresses of Osiris's own programs."),
    ("trouble", "Troubleshooting", "Measuring tools. They slow Osiris down while they are on."),
)


@dataclass(frozen=True)
class Words:
    group: str
    label: str
    help: str
    unit: str = ""
    scale: int = 1          # what is stored is what is shown times this
    empty: str = ""         # what an empty box means
    seldom: bool = False
    hidden: bool = False    # edited on another page, or no longer used
    choices: tuple[tuple[str, str], ...] = ()  # when only these words are accepted


def _memory(name: str, does: str) -> Words:
    return Words("services", f"Memory limit: {name}", f"The most memory {does} may use, such as 3G "
                 "or 512M. Over it, the program is restarted.", empty="No limit", seldom=True)


def _pool(name: str, does: str) -> Words:
    return Words("services", f"Database connections: {name}",
                 f"How many connections {does} may hold open at once.", seldom=True)


def _backup_time(label: str) -> Words:
    return Words("storage", label, "When it runs, written as systemd does: Sun 02:00:00 is every "
                 "Sunday at two, *-*-* 04:30:00 is every day.", empty="The usual time", seldom=True)


WORDS: dict[str, Words] = {
    # Agents and mail
    "wake.enabled": Words("agents", "Let agents wake each other",
        "A manager and the agents it manages may nudge each other to start working. Mail is "
        "separate, below."),
    "wake.trigger.enabled": Words("agents", "Let mail wake agents",
        "Off means all mail waits until somebody looks. Everything below about mail needs this."),
    "wake.dm_resume": Words("agents", "Resume a stopped agent when it gets direct mail",
        "Each resume costs usage. Off means only agents that are still open are told."),
    "wake.trigger.projects": Words("agents", "Only these projects",
        "Projects that mail to all may wake, separated by commas.", empty="Every project"),
    "wake.trigger.poke_only": Words("agents", "Mail to a whole project never starts a session",
        "It is only typed into a session that is already open."),
    "wake.hourly_budget": Words("agents", "Most wakes in an hour, everyone together",
        "Past 80% of it only urgent mail wakes anyone. 0 means no limit.", "wakes"),
    "wake.seat_hourly_cap": Words("agents", "Most wakes in an hour, one agent",
        "Stops two agents from waking each other in circles. 0 means no limit.", "wakes"),
    "wake.message_attempts": Words("agents", "Tries for one message",
        "How many times one message may wake a project before you are told instead.", "tries"),
    "wake.model": Words("agents", "Model for mail wake-ups",
        "Used when an agent is started only to read its mail, and for any agent that has no "
        "model of its own yet.",
        empty="Claude Code's usual model"),
    "wake.dm_resume_model": Words("agents", "Model when direct mail resumes an agent",
        "Anything set here replaces the model the agent was working with.",
        empty="The agent's own model"),
    "wake.trigger.rate_cap": Words("agents", "Most wakes for one project",
        "Counted over the period below. For direct mail between a manager and an agent, the two "
        "have this limit together.", "wakes", seldom=True),
    "wake.trigger.window_secs": Words("agents", "Period for that limit",
        "How far back wakes of one project are counted.", "minutes", 60, seldom=True),
    "wake.trigger.grace_secs": Words("agents", "Pause after waking a project",
        "Time a woken session gets to read its mail before another may be started.",
        "minutes", 60, seldom=True),
    "wake.mail_lease_secs": Words("agents", "Time to answer before mail comes back",
        "Mail an agent opened but did not settle is delivered again after this.",
        "minutes", 60, seldom=True),
    "wake.dm_sweep_max_age_secs": Words("agents", "Oldest mail that may wake an agent",
        "For mail that was missed when it arrived. Older mail stays readable but wakes nobody. "
        "0 means any age.",
        "hours", 3600, seldom=True),
    "wake.owner_live_secs": Words("agents", "Counts as running for",
        "How long after its last sign of life a session still counts as running.",
        "minutes", 60, seldom=True),
    "wake.dm_active_secs": Words("agents", "Counts as busy for",
        "A session active this recently gets mail at the end of its turn instead of being woken.",
        "seconds", seldom=True),
    "wake.poke_min_idle_secs": Words("agents", "Quiet time before typing into a session",
        "Mail is never typed into a window that changed more recently than this.",
        "minutes", 60, seldom=True),
    "wake.stale_idle_mins": Words("agents", "Treat a silent session as idle after",
        "A session listed as running with no new turn for this long is woken like an idle one. "
        "0 turns this off.", "minutes", seldom=True),
    "wake.resume.ceiling_bytes": Words("agents", "Largest conversation to resume",
        "A recent part bigger than this looks damaged, and a fresh session is started instead.",
        "MB", 1_000_000, seldom=True),
    "wake.resume.min_tail_bytes": Words("agents", "Smallest conversation to resume",
        "With less than this since it was last shortened, there is nothing to resume.",
        "bytes", seldom=True),
    "wake.allowed_tools": Words("agents", "Tools a woken agent may use",
        "Names as Claude Code knows them, separated by commas.",
        empty="Whatever the project already allows", seldom=True),
    "wake.launch_substrate": Words("agents", "How sessions are started",
        "Through Claude Code they appear in its own list. The older way is for emergencies.",
        choices=(("harness", "Through Claude Code"), ("pty", "The older way")), seldom=True),
    "daemon.boot_reissue.houses": Words("agents", "Keep instructions fresh in these projects",
        "Agents' standing instructions are rewritten when the template changes. Project names "
        "separated by commas, or * for all.", empty="Nowhere"),
    "daemon.lease_refuse.enabled": Words("agents", "Refuse a second session for the same agent",
        "Off only notes that it happened.", seldom=True),
    # Background jobs
    "daemon.obligation_hygiene.enabled": Words("jobs", "Remind owners of forgotten work",
        "Reminds after 7 quiet days, and tells you after 7 more. It never closes anything."),
    "daemon.no_regrow.enabled": Words("jobs", "Turn long-forgotten promises into plain tasks",
        "After 7 days past their date. Nothing is closed, and the owner is told."),
    "daemon.landing_audit.enabled": Words("jobs", "Point out work that never reached main",
        "Keeps one item that lists every branch left unmerged for 48 hours."),
    "daemon.pit_watch.enabled": Words("jobs", "Notice when an agent does not answer its manager",
        "Tells you after a request has gone unread for a while."),
    "daemon.tree_ingest_alarm.enabled": Words("jobs", "Ask owners to add missing projects",
        "Opens an item and mails the owner once for a folder that is not in the graph yet. It "
        "adds nothing by itself."),
    "miner.abstention.enabled": Words("jobs", "Suggest where loose notes belong",
        "Looks for notes with no project and asks you where to file them."),
    "daemon.closure_miner.enabled": Words("jobs", "Close items a commit names",
        "Only when the commit names the item itself and nobody has worked on it. A weaker match "
        "is marked for you to judge."),
    "daemon.phantom_heal.enabled": Words("jobs", "Clean up sessions that never started",
        "Folds away new sessions that never took a turn.", seldom=True),
    "daemon.phantom_fold_reap.enabled": Words("jobs", "Clean up duplicate agent records",
        "Only where a running program shows which record is the real one, or where all but one "
        "of the projects on it are retired.", seldom=True),
    "daemon.fleet_reconcile.enabled": Words("jobs", "Tidy agent records in bulk",
        "Carries out the same clean-up that can be run by hand. Records marked for you are never "
        "touched.", seldom=True),
    "daemon.retention_heartbeat.enabled": Words("jobs", "Keep the database small",
        "Deletes delivery records after 30 days and audit records after 90, packs away replaced "
        "values, and shrinks the tables at night."),
    "daemon.soul_cold_tier.enabled": Words("jobs", "Compress old conversations",
        "Those untouched for 30 days take less room. They stay readable."),
    "compaction.fallback.enabled": Words("jobs", "Shrink the database by day if nights are missed",
        "After two missed nights it runs once by day, when the computer is quiet. It needs the "
        "setting that keeps the database small."),
    "compaction.fallback.max_load": Words("jobs", "Quiet enough means load under",
        "The computer's one-minute load average.", seldom=True),
    # Filing suggestions
    "miner.daily_budget_base": Words("filing", "New suggestions a day",
        "The most for one project. It gets fewer the more often you say no there.", "notes"),
    "miner.new_pair_starter_budget": Words("filing", "First suggestions for a new project",
        "How many to try before you have judged any.", "notes", seldom=True),
    "miner.zero_acceptance_window_days": Words("filing", "Go quiet after only a no for",
        "A kind of suggestion you said no to, and never yes, in this time is not made.", "days"),
    # Storage limits
    "backup.offload_stale_days": Words("storage", "Tell me when a copy is older than",
        "For each place backups are copied to. 0 turns the warning off.", "days"),
    "backup.wal_backlog_gb": Words("storage", "Tell me when change logs pile up past",
        "They are cleaned weekly; more than this means that did not happen. 0 turns it off.",
        "GB"),
    "backup.thin_weeks": Words("storage", "Keep weekly backups for",
        "Beyond the daily ones. 0 keeps them for ever.", "weeks"),
    "backup.thin_size_ceiling_gb": Words("storage", "Tell me when backups grow past",
        "0 means no limit.", "GB"),
    "backup.vault_path": Words("storage", "Folder for backups on this computer",
        "Where backups are written before they are copied elsewhere.",
        empty="The usual folder", seldom=True),
    "backup.offload_targets": Words("storage", "Places backups are copied to", "Drives and "
        "servers.", hidden=True),
    "console.list": Words("storage", "The agent list", "Pins, order, filter and sort of the agent "
        "list on Conversations.", hidden=True),
    "backup.offbox_repositories": Words("storage", "Older list of backup places",
        "Replaced by the list on the Backups page.", hidden=True),
    "backup.timer_schedule.osiris-backup.timer": _backup_time("Daily database backup"),
    "backup.timer_schedule.osiris-wal-pull.timer": _backup_time("Copying change logs"),
    "backup.timer_schedule.osiris-base-backup.timer": _backup_time("Weekly full backup"),
    "backup.timer_schedule.osiris-prune-manifest.timer": _backup_time("Clean-up plan"),
    "backup.timer_schedule.osiris-prune-apply.timer": _backup_time("Clean-up"),
    "backup.timer_schedule.osiris-preflight.timer": _backup_time("Weekly restore test"),
    # Map
    "layout.tick_seconds": Words("map", "Place new things on the map every",
        "Shorter keeps the map fresher and works the computer harder.", "minutes", 60),
    "layout.batch_size": Words("map", "New things placed each time",
        "The rest wait for the next round.", "things", seldom=True),
    "layout.physics_max_bytes": Words("map", "Memory limit for a full new layout",
        "A step that would need more is refused.", "MB", 1_000_000, seldom=True),
    "layout.physics_declump_budget_secs": Words("map", "Time limit for spreading crowds apart",
        "Part of a full new layout.", "seconds", seldom=True),
    # Outside services
    "secrets.etherscan_api_key": Words("keys", "Etherscan key",
        "For reading Ethereum records. It is stored on this computer and never shown again."),
    # Services
    "daemon.osiris_mcp.memory_max": _memory("agent tools", "the program agents talk to"),
    "daemon.osiris_worker.memory_max": _memory("background jobs", "the background worker"),
    "daemon.osiris_pulse.memory_max": _memory("activity watch", "the program that reads sessions"),
    "daemon.osiris_console.memory_max": _memory("console", "this console"),
    "daemon.osiris_mcp.pool_size": _pool("agent tools", "the program agents talk to"),
    "daemon.osiris_worker.pool_size": _pool("background jobs", "the background worker"),
    "daemon.osiris_api.pool_size": _pool("console", "this console"),
    "daemon.osiris_manager.pool_size": _pool("manager", "the program that starts agents"),
    "daemon.osiris_console.host": Words("services", "Console address",
        "127.0.0.1 keeps the console on this computer. Any other address lets other computers "
        "reach it.", seldom=True),
    "daemon.osiris_console.port": Words("services", "Console port",
        "The number after the colon in the console's address.", seldom=True),
    "daemon.osiris_console.graceful_shutdown_secs": Words("services", "Wait when restarting",
        "Time open pages get to finish before the console stops.", "seconds", seldom=True),
    "daemon.osiris_pulse.watch_interval_secs": Words("services", "Read sessions every",
        "How often new session activity is collected.", "minutes", 60, seldom=True),
    "daemon.osiris_pg_autotune.schedule": Words("services", "Tune the database",
        "When its memory settings are fitted to this computer.", empty="The usual time",
        seldom=True),
    "ingest.transcripts_root": Words("services", "Folder with session transcripts",
        "Where Claude Code keeps them.", empty="As the service was set up", seldom=True),
    "ingest.transcript_scan_max_bytes": Words("services", "Largest transcript to read",
        "Bigger ones are skipped.", "MB", 1_048_576, seldom=True),
    "soul_key.rp_id": Words("services", "Site name for security keys",
        "Must match the name in the address bar. Keys added under another name stop opening.",
        seldom=True),
    # The status bar's own choices, edited from the bar itself
    "console.chin": Words("map", "Status bar", "Which items the bar along the bottom shows, in "
        "what order, and how big. Changed from the bar itself.", hidden=True),
    # Troubleshooting
    "diag.memory_enabled": Words("trouble", "Allow memory measurements of the console",
        "Lets a short measurement be started by hand."),
    "diag.worker_boot_memtrace.enabled": Words("trouble", "Measure the worker's memory at start",
        "Writes the result to its log once."),
}

_SERVICES = {"osiris-worker": "the background worker", "osiris-mcp": "the agent tools",
             "osiris-console": "this console", "osiris-manager": "the program that starts agents"}


def when(effect: str) -> str:
    """When a saved change starts to count."""
    if effect.startswith("restart:"):
        unit = effect.removeprefix("restart:")
        return f"It counts once {_SERVICES.get(unit, unit)} has restarted."
    return {"next_tick": "It counts from the next time this runs.",
            "next_deploy": "It counts from the next update of Osiris."}.get(
                effect, "It counts within half a minute.")


@dataclass(frozen=True)
class Repair:
    key: str
    label: str
    help: str
    command: str = ""   # set when it may only be carried out from a terminal


REPAIRS: tuple[Repair, ...] = (
    Repair("desk_triage", "Clear old mail that needs nothing from you",
        "Settles notices, answered questions and long-old requests from agents."),
    Repair("automated_desk_backlog", "Clear old automatic notices",
        "Settles notices from scheduled jobs older than a day. Questions and decisions stay."),
    Repair("repack_cleanup", "Clean up after an interrupted database shrink",
        "Removes the leftover copy and log tables. It refuses while a shrink is running."),
    Repair("stale_in_repo_abstentions", "Drop settled filing questions",
        "For notes that have a project by now."),
    Repair("abstention_churn_collapse", "Thin out repeated filing answers",
        "Keeps the first and the latest of each and deletes the copies between them. The deleted "
        "copies cannot be brought back."),
    Repair("lineage_repo_links", "Give notes the project of their author",
        "Only notes that are linked to nothing."),
    Repair("agent_project_links", "Move projects from old sessions to their successors",
        "For links still held by an agent record that was replaced."),
    Repair("bootstrap_orphan_references", "Reconnect project documents",
        "Links a document to the project its name points to."),
    Repair("boot_alarm_commit_links", "Link start-up warnings to their commit",
        "Only warnings that are linked to nothing."),
    Repair("task_sync_citation_links", "Link copied tasks to the item they name",
        "Only tasks that are linked to nothing."),
    Repair("closed_by_real_sources", "Correct who closed old items",
        "Replaces stand-in names with the person or program that did it."),
    Repair("provenance_possible_upstream", "Add likely sources to old notes",
        "For notes written before sources were recorded."),
    Repair("operator_charter", "Give yourself authority over every project",
        "Adds the projects you do not hold yet.",
        command="osiris backfill operator_charter --apply --because "),
)


def for_page(settings: list[dict[str, object]]) -> dict[str, object]:
    """The settings list with its words, as the Settings page reads it."""
    out = []
    for item in settings:
        w = WORDS[str(item["key"])]
        if w.hidden:
            continue
        # nothing saved: what the running service was started with is what counts, not our default
        # (an empty box already says that, so a value of the service's own goes beside it)
        said_by_empty = item["default"] in (None, "") and str(item["effect"]) not in (
            "immediate", "next_tick")
        if not item["saved"] and item["live"] is not None and not said_by_empty:
            item = {**item, "value": item["live"], "live": None}
        out.append({**item, "group": w.group, "label": w.label, "help": w.help, "unit": w.unit,
                    "scale": w.scale, "empty": w.empty, "seldom": w.seldom,
                    "choices": [list(c) for c in w.choices], "when": when(str(item["effect"]))})
    order = {key: n for n, key in enumerate(WORDS)}
    out.sort(key=lambda i: order[str(i["key"])])
    return {"settings": out,
            "groups": [{"key": k, "name": n, "help": h} for k, n, h in GROUPS],
            "repairs": [{"key": r.key, "label": r.label, "help": r.help, "command": r.command}
                        for r in REPAIRS]}
