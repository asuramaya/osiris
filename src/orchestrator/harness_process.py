"""Process-lifecycle adapter for coding-agent harnesses: spawn, resume, list, one-shot
reply, and stop. This is distinct from src/ingest/harness/, which normalizes a harness's
own transcript into TurnRows as a read-only concern; this module owns process lifecycle
instead. The two stay deliberately separate rather than being folded into one Protocol.

Six capabilities are supported, and none should be added without a design pass: spawn
(start a fresh persistent background session), resume (continue an existing persistent
session), reply (the one-shot headless turn used by automated wake/triage handling, with
a cost result attached; this is not the same as spawn/resume's `--bg` persistence),
list_sessions, stop, and materialize (write a harness's native transcript file back to
disk from the stored copy alone). Every adapter declares its own capabilities()
statically; whenever the active adapter lacks a capability a caller needs, it refuses
with a named reason dict, `{"error": ...}`, the same idiom other refusal paths in this
codebase already use, rather than raising an exception.

Materialize is the one capability that touches the graph database, unlike the other five
(which are pure subprocess/file IO): it takes an explicit `pool: asyncpg.Pool` parameter,
the same dependency-injection style trigger.py's own resume-materialization functions
already use for their own callers (never a fetched global singleton, which would tie
this process-lifecycle module to one specific daemon's pool lifecycle). ClaudeAdapter's
materialize is a thin wrap around `SoulStore.rematerialize_to_disk`, the same function the
MCP `rematerialize` tool and the `osiris rematerialize` CLI command already call directly;
this adapter method exists so a caller going through the harness-abstraction layer
(rather than assuming Claude) can ask whether a given harness can materialize a session,
the same way it already asks about spawn/resume/stop.

The dsh and crush adapters refuse materialize by name: both have a read-only harness
adapter (src/ingest/harness/) that can discover their own session files, but neither has
a verbatim store to materialize from. SoulStore.backfill() is scoped to claude-code only
(Crush is SQLite-backed with no line-oriented raw concept, which is out of scope here on
purpose), so there is nothing in soul_lines for either harness yet. Refusing honestly now,
until a verbatim-ingest path exists for either harness, is the graceful degradation this
design calls for rather than a stub that pretends to work.

The Claude adapter is a thin wrap, not a rewrite: every method calls one of trigger.py's
own five existing functions (_spawn_claude_bg, _spawn_claude, _claude_agents_json,
_real_kill_pid, _clear_stale_stopped_record) verbatim, with zero behavior change for the
harness already running in production.

The dsh adapter is the clearest example of graceful degradation: it supports
list_sessions only, built on DshSessionAdapter.enumerate(). There is no dsh
process-control surface anywhere in this codebase today (confirmed live), so
spawn/resume/reply/stop refuse by name rather than pretend to support them.

The crush adapter: spawn (via `crush run <prompt>`, fire-and-forget, the same discipline
as `_spawn_claude`) and list_sessions (via `crush session list --json`) are real;
resume/reply/stop refuse by name. Crush's CLI does support continuing a session
(`--session`/`--continue`), but this work was scoped to exactly these two capabilities,
matching the dsh adapter's narrower shape rather than building the rest speculatively.

A live-measured quirk, not documented anywhere (found by running the real binary):
`crush session list --json --cwd <dir>` silently returns `[]` regardless of what is on
disk. The `--cwd` flag is a no-op for this subcommand (confirmed: a project with a real,
non-empty crush.db returned `[]` via `--cwd`, then the correct row via the same command
run with the subprocess's own OS-level cwd set to that directory instead). So
`list_sessions` sets the subprocess's own `cwd=`, exactly like `_claude_agents_json`
already does for a different reason (repo-scoped listing), never the `--cwd` flag, which
this adapter never passes to `session list` at all. Cursor stays a stub:
capabilities() = frozenset(), nothing built.

Selection: `resolve_process_adapter()` reads Settings.osiris_harness_adapter ('auto' by
default; pydantic-settings already reads the OSIRIS_HARNESS_ADAPTER env var into that
field by name). 'auto' picks the first available() adapter in [claude, dsh, crush,
cursor] order; naming one explicitly forces it even when unavailable, so every
capability then refuses by name instead of silently falling through to a different
harness than the one asked for. available() is cached per adapter instance so the reply
lane does not shell out to `which` on every wake."""
from __future__ import annotations

import asyncio
import json
import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import asyncpg

CAPABILITIES = frozenset(
    {"spawn", "resume", "reply", "list_sessions", "stop", "materialize"})


def _refuse(adapter_name: str, capability: str, declared: frozenset[str]) -> dict[str, Any]:
    return {"error": f"adapter {adapter_name!r} does not support {capability!r}, "
                     f"declared: {sorted(declared) or 'none'}"}


class ProcessAdapter(Protocol):
    """One harness's process lifecycle: spawn, resume, reply, list_sessions, stop, plus the
    capability declaration every caller checks before calling any of the five. Every method
    below is async (real subprocess or daemon IO); `capabilities()`/`available()` are sync
    (a static declaration and a cheap on-box presence check, respectively)."""

    name: str

    def capabilities(self) -> frozenset[str]: ...

    def available(self) -> bool: ...

    async def spawn(
        self, *, repo: str, prompt: str | None = None, job_dir: str | None = None,
        model: str | None = None, allowed_tools: str | None = None, name: str | None = None,
        permission_mode: str | None = None,
    ) -> dict[str, Any]: ...

    async def resume(
        self, *, repo: str, session_id: str, prompt: str | None = None,
        model: str | None = None, allowed_tools: str | None = None,
    ) -> dict[str, Any]: ...

    async def reply(
        self, *, repo: str, prompt: str, job_dir: str | None = None,
        resume_session: str | None = None, model: str | None = None,
        allowed_tools: str | None = None, spawn_parent: str | None = None,
    ) -> dict[str, Any]: ...

    async def list_sessions(
        self, *, cwd: str | None = None, include_completed: bool = False,
    ) -> list[dict[str, Any]]: ...

    async def stop(
        self, *, session_id: str | None = None, pid: int | None = None,
    ) -> dict[str, Any]: ...

    async def materialize(
        self, *, pool: asyncpg.Pool, anchor_sid: str, dest: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]: ...

    # What a session asks a person with choices or a plan, and the person's answers to it.
    def waiting_questions(self, session_id: str) -> dict[str, Any] | None: ...

    async def answer_questions(self, *, session_id: str, id: str, answers: dict[str, str],
                               plan: str | None = None) -> dict[str, Any]: ...

    # The five questions the rest of the code asks of a program, and nothing else:
    # who runs, start (spawn/resume above), stop and restart, where, reachable.
    async def who_runs(
        self, *, session_id: str | None = None, cwd: str | None = None,
        include_completed: bool = False, strict: bool = True,
    ) -> list[dict[str, Any]]: ...

    async def restart(self, *, session_id: str) -> dict[str, Any]: ...

    def where(self, session_id: str) -> dict[str, str]: ...

    async def reachable(self) -> dict[str, Any]: ...

    # Step two: say, waiting, answer; mode and model; attended; commands; cost and limits.
    async def say(self, *, session_id: str, text: str) -> dict[str, Any]: ...

    def waiting(self, session_id: str) -> dict[str, Any]: ...

    def answer(self, *, base: Path, request_id: str, decision: str,
               token: str) -> dict[str, Any]: ...

    def panel(self, state: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]: ...

    async def change_mode(self, pool: asyncpg.Pool, session: str, mode: str,
                          **how: Any) -> dict[str, Any]: ...

    async def is_attended(self, row: dict[str, Any]) -> bool: ...

    def commands(self, cwd: str | None) -> list[dict[str, str]]: ...

    async def cost(self, *, session_id: str, cwd: str | None = None) -> dict[str, Any]: ...

    def limits(self, *, renders: Path | None = None, now: float | None = None,
               absent_ok: bool = False) -> dict[str, Any]: ...

    # What the operator is told about the program itself: its login and its version.
    async def login(self) -> dict[str, Any]: ...

    async def version(self, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]: ...

    async def update_attempt(self) -> dict[str, str] | None: ...

    # The newest version the program's makers have published, for the channel this computer
    # follows: {version, channel} or None. One plain read of a public address; nothing about this
    # computer is sent.
    async def newest_release(self) -> dict[str, str] | None: ...

    async def compact(self, *, session_id: str, keep: str = "") -> dict[str, Any]: ...

    # What the program lets a person choose for one chat: how hard it thinks.
    def effort_levels(self) -> list[str]: ...

    async def set_effort(self, *, session_id: str, level: str) -> dict[str, Any]: ...

    # What is connected to the program on this computer, to look at: tools (servers) and plugins.
    async def connected(self, cwd: str | None = None) -> dict[str, Any]: ...

    # The point at which the program condenses a chat by itself, for one model.
    def condense_window(self, model: str) -> dict[str, Any]: ...

    def set_condense_window(self, model: str, tokens: int | str | None) -> dict[str, Any]: ...

    def undo_condense_window(self) -> dict[str, Any]: ...

    async def fork_plan(self, *, session_id: str, at: str) -> dict[str, Any]: ...

    async def fork(self, *, session_id: str, at: str, repo: str, notice: Any = "",
                   model: str | None = None, before_start: Any = None) -> dict[str, Any]: ...


# ---- Claude Code: the one place that names its program, its folder and its words ----------
# Files outside this one build no Claude Code command line and read no folder of its own
# (tests/test_one_door_to_the_program.py keeps the list of those that still do, and it only
# gets shorter). They ask the adapter, or take the argument list from the functions below.

PROGRAM = "claude"
LIMITS_FRESH = 3 * 3600.0   # a plan-use reading older than this is not shown as now


def is_body(exe: str | None) -> bool:
    """Whether this executable is really the packaged program (`.../claude/versions/<ver>`) and
    not another process that shares its cut-short name. A structural check, never a version
    string: the installer replaces the binary in place at every update. A vanished process
    (no executable) is refused, never assumed innocent."""
    if not exe:
        return False
    p = Path(exe)
    return p.parent.name == "versions" and p.parent.parent.name == PROGRAM


def is_spare(cmdline: bytes) -> bool:
    """A pre-warmed process of the program that has run nothing and belongs to nobody. It is
    told by its command line, never by its folder or executable, which look like a real body's;
    so it is never the occupant of anything."""
    return b"bg-spare" in cmdline


def started_by(environ: bytes) -> tuple[str, int] | None:
    """Whose program this is: the session and the process id of the agent that started it, which the
    program writes into the environment of everything it starts. None when that is not stated in
    full. Only these three names are looked at: a key for its messages stands beside them."""
    said: dict[bytes, str] = {}
    for part in environ.split(b"\0"):
        name, _, value = part.partition(b"=")
        if name in (b"AI_AGENT", b"CLAUDE_CODE_SESSION_ID", b"CLAUDE_PID"):
            said[name] = value.decode("utf8", "replace")
    session, pid = said.get(b"CLAUDE_CODE_SESSION_ID", ""), said.get(b"CLAUDE_PID", "")
    if (not said.get(b"AI_AGENT", "").startswith("claude-code") or not pid.isdigit()
            or not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", session)):
        return None
    return session, int(pid)


def jobs_root() -> Path:
    """The folder where the program keeps one folder for each session it runs or ran."""
    return Path.home() / ".claude" / "jobs"


def job_folder(key: str) -> Path:
    return jobs_root() / key


def attach_command(session: str) -> str:
    """What a person types in a terminal to look at a running session."""
    return f"{PROGRAM} attach {session}"


def command(*words: str) -> list[str]:
    """The program and these words after it."""
    return [PROGRAM, *words]


def attach_argv(short: str) -> list[str]:
    return [PROGRAM, "attach", short]


def auth_status_argv() -> list[str]:
    """The program's own answer about the login: JSON, and an exit code that is 1 when out."""
    return [PROGRAM, "auth", "status", "--json"]


LOGIN_COMMAND = f"{PROGRAM} auth login"
UPDATE_COMMAND = f"{PROGRAM} update"


def _version_key(name: str) -> tuple[int, ...]:
    return tuple(int(p) for p in name.split(".") if p.isdigit())


def installed_versions() -> list[str]:
    """The versions of the program on this computer, oldest first."""
    folder = Path.home() / ".local" / "share" / PROGRAM / "versions"
    try:
        names = [p.name for p in folder.iterdir() if p.name[:1].isdigit()]
    except OSError:
        return []
    return sorted(names, key=_version_key)


def current_version() -> str | None:
    """The version a start of the program picks now: where its launcher points."""
    try:
        return (Path.home() / ".local" / "bin" / PROGRAM).resolve().name
    except OSError:
        return None


def version_of_process(pid: int) -> str | None:
    """The version of the program a running process is, from its own executable."""
    import os

    try:
        exe = Path(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        return None
    return exe.name if exe.parent.name == "versions" and exe.name[:1].isdigit() else None


def last_update_attempt(text: str) -> dict[str, str] | None:
    """What `doctor` says about the last try to update: {result, on}, or None."""
    import re

    plain = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", text).replace("\r", "")
    found = re.search(r"Last update attempt:\s*(.+?)\s+[\u2014-]\s+(\d{4}-\d{2}-\d{2})", plain)
    return {"result": found.group(1), "on": found.group(2)} if found else None


def words_of(text: str) -> str:
    """A first message or a waking word as words (see claude_daemon.as_words): never a command of
    the program. The condensing word of our own may stand."""
    from src.ingest.harness import claude_daemon

    return claude_daemon.as_words(text, allow=("/compact",))


SHELL_REFUSED = ("A message that begins with ! is run by the program as a command, so it is not "
                 "sent as words. Start it with another character.")


RELEASES = "https://downloads.claude.ai/claude-code-releases/"
CHANNELS = ("latest", "stable")


def update_channel() -> str:
    """The channel this computer's program follows for updates (its settings file; "latest" where
    it says nothing)."""
    got, _why = _read_settings()
    word = (got or {}).get("autoUpdatesChannel")
    return word if word in CHANNELS else CHANNELS[0]


def read_newest_release(channel: str, *, opener: Any = None) -> str | None:
    """The version the makers publish on `channel`, or None when it cannot be read. A plain GET
    that carries nothing about this computer: no version, no id, only a generic client name."""
    import re
    import urllib.request

    request = urllib.request.Request(RELEASES + channel, headers={"User-Agent": "version-check"})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=10) as got:
            text = got.read(64).decode("ascii", "replace").strip()
    except (OSError, ValueError):
        return None
    return text if re.fullmatch(r"\d+(\.\d+){1,3}", text) else None


def stop_argv(key: str) -> list[str]:
    return [PROGRAM, "stop", key]


def forget_argv(key: str) -> list[str]:
    """Takes a stopped session's own record away."""
    return [PROGRAM, "rm", key]


def restart_argv(session: str) -> list[str]:
    return [PROGRAM, "respawn", session]


def roster_argv(*, cwd: str | None = None, include_completed: bool = False) -> list[str]:
    cmd = [PROGRAM, "agents", "--json"]
    if cwd:
        cmd += ["--cwd", cwd]
    if include_completed:
        cmd.append("--all")
    return cmd


def background_argv(
    *, resume_session: str | None = None, name: str | None = None, model: str | None = None,
    allowed_tools: str | None = None, settings: str | None = None, prompt: str | None = None,
    permission_mode: str | None = None,
) -> list[str]:
    """A session that stays: started in the background, or brought back by its id. A permission
    mode is for a NEW session only: any option on a resume starts a copy, so it is refused here."""
    cmd = [PROGRAM, "--bg"]
    if resume_session:
        cmd += ["--resume", resume_session]
    if name:
        cmd += ["-n", name]
    if model:
        cmd += ["--model", model]
    if allowed_tools:
        cmd += ["--allowedTools", allowed_tools]
    if permission_mode:
        if resume_session:
            raise ValueError("A permission mode is chosen for a new chat, never for a resumed one.")
        cmd += ["--permission-mode", permission_mode]
    if settings:
        cmd += ["--settings", settings]
    if prompt:
        cmd += ["--", words_of(prompt)]   # `--`: --allowedTools takes every value up to it
    return cmd


def continue_argv(resume_session: str, prompt: str | None) -> list[str]:
    """A session that keeps its own record continues by it, and any option would start a copy."""
    return [PROGRAM, "--bg", "--resume", resume_session,
            *(["--", words_of(prompt)] if prompt else [])]


def headless_argv() -> list[str]:
    """One answer and the end: the lane of a woken, triaged or extracting call."""
    return [PROGRAM, "-p", "--output-format", "json"]


def claude_pty_argv(model: str | None) -> list[str]:
    """The single argv builder for a `claude` PTY session. trigger.py's own PTY-broker
    fallback lane and cli.py's `_cmd_launch_pty` each built an identical
    `["claude", *(["--model", m] if m else [])]` independently before this existed. Neither
    lane execs this argv directly (both hand it to osiris-manager's pty_spawn over the claim
    socket), so it stays a bare builder rather than a ProcessAdapter method, but it is now
    the only place that decides what a `claude` PTY argv looks like."""
    return ["claude", *(["--model", model] if model else [])]


def settings_file() -> Path:
    """The program's own settings file (the person's, never ours)."""
    return Path.home() / ".claude" / "settings.json"


CONDENSE_ENV = "CLAUDE_CODE_AUTO_COMPACT_WINDOW"
CONDENSE_LOWEST = 100_000


def _read_settings() -> tuple[dict[str, Any] | None, str]:
    """(the file's content, "") or (None, why it cannot be used). A missing file is empty."""
    import json

    path = settings_file()
    try:
        raw = path.read_text()
    except FileNotFoundError:
        return {}, ""
    except OSError as exc:
        return None, f"The settings file cannot be read: {exc}"
    if not raw.strip():
        return {}, ""
    try:
        got = json.loads(raw)
    except ValueError:
        return None, "The settings file is not valid JSON, so it is left as it is."
    if not isinstance(got, dict):
        return None, "The settings file is not an object, so it is left as it is."
    return got, ""


def condense_window_of(model: str) -> dict[str, Any]:
    """What the program will do for this model: {known, tokens (int or "auto"), from}."""
    import os

    env = os.environ.get(CONDENSE_ENV, "").strip()
    got, why = _read_settings()
    if got is None:
        return {"known": False, "why": why, "env": env or None}
    models = got.get("modelSettings")
    mine = models.get(model) if isinstance(models, dict) else None
    value = mine.get("autoCompactWindow") if isinstance(mine, dict) else None
    where = "model setting"
    if value is None:
        value = got.get("autoCompactWindow")
        where = "top-level setting"
    if value is None:
        value, where = "auto", "default"
    if isinstance(value, str) and value.isdigit():
        value = int(value)
    if not (value == "auto" or (isinstance(value, int) and not isinstance(value, bool))):
        value, where = "auto", "default"
    return {"known": True, "tokens": value, "from": where, "env": env or None,
            "env_wins": bool(env), "why": ""}


def _indent_of(raw: str) -> int | str:
    for line in raw.splitlines()[1:6]:
        stripped = line.lstrip(" \t")
        if stripped and stripped != line:
            return line[: len(line) - len(stripped)]
    return 2


def set_condense_window_of(model: str, tokens: int | str | None) -> dict[str, Any]:
    """Write ONLY modelSettings.<model>.autoCompactWindow, every other key and its order as
    they stood, once the file is kept beside as it was. A file that is not valid JSON is never
    touched. tokens None or "auto" is automatic."""
    import json
    import os
    import tempfile

    if not model or not isinstance(model, str):
        return {"changed": False, "why": "There is no model to set it for."}
    if tokens is None or tokens == "auto":
        value: int | str = "auto"
    elif isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= CONDENSE_LOWEST:
        value = tokens
    else:
        return {"changed": False,
                "why": f"A point is {CONDENSE_LOWEST // 1000}k tokens or more, or Automatic."}
    path = settings_file()
    got, why = _read_settings()
    if got is None:
        return {"changed": False, "why": why}
    models = got.get("modelSettings")
    if models is None:
        models = got["modelSettings"] = {}
    if not isinstance(models, dict):
        return {"changed": False, "why": "The settings file keeps its model settings in a form "
                "not understood, so it is left as it is."}
    mine = models.get(model)
    if mine is None:
        mine = models[model] = {}
    if not isinstance(mine, dict):
        return {"changed": False, "why": "The settings file keeps this model's settings in a "
                "form not understood, so it is left as it is."}
    before = mine.get("autoCompactWindow")
    if before == value:
        return {"changed": False, "unchanged": True, "why": "It stood so already.",
                "before": before}
    mine["autoCompactWindow"] = value
    try:
        raw = path.read_text() if path.exists() else ""
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
        path.parent.mkdir(parents=True, exist_ok=True)
        keep = path.with_name(path.name + ".osiris-before")
        fd = os.open(keep, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(raw)
        os.chmod(keep, 0o600)
        text = json.dumps(got, indent=_indent_of(raw), ensure_ascii=False) + "\n"
        tmp = tempfile.NamedTemporaryFile(
            "w", dir=path.parent, prefix=path.name + ".", delete=False)
        with tmp:
            tmp.write(text)
        os.chmod(tmp.name, mode)
        os.replace(tmp.name, path)
    except OSError as exc:
        return {"changed": False, "why": f"The settings file could not be written: {exc}"}
    return {"changed": True, "model": model, "before": before, "after": value,
            "kept": str(keep), "why": ""}


def undo_condense_window_of() -> dict[str, Any]:
    """Put the file back as it stood before the last change (the copy kept beside it)."""
    import os

    path = settings_file()
    keep = path.with_name(path.name + ".osiris-before")
    if not keep.is_file():
        return {"changed": False, "why": "There is nothing kept to go back to."}
    try:
        text = keep.read_text()
        mode = path.stat().st_mode & 0o777 if path.exists() else 0o600
        tmp = path.with_name(path.name + ".osiris-undo")
        tmp.write_text(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        keep.unlink()
    except OSError as exc:
        return {"changed": False, "why": f"The settings file could not be put back: {exc}"}
    return {"changed": True, "why": ""}


EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
_PLUGIN_LIST_SECONDS = 20.0


def plugin_list_argv() -> list[str]:
    """The program's own list of installed plugins: JSON, reads and writes nothing."""
    return [PROGRAM, "plugin", "list", "--json"]


def _server_row(name: str, spec: Any, where: str) -> dict[str, Any] | None:
    """One connected tool for the page: its name, how it connects and from where it comes. A
    program's arguments, its environment and the path or query of an address can hold a secret, so
    only the program's own name or the address's host is kept."""
    from urllib.parse import urlsplit

    if not isinstance(spec, dict):
        return None
    url = spec.get("url")
    if isinstance(url, str) and url:
        host = urlsplit(url).hostname or ""
        return {"name": name, "how": "an address", "what": host, "where": where}
    command = spec.get("command")
    if isinstance(command, str) and command:
        return {"name": name, "how": "a program on this computer",
                "what": Path(command).name, "where": where}
    return {"name": name, "how": "unknown", "what": "", "where": where}


def servers_of(cwd: str | None, *, home: Path | None = None) -> list[dict[str, Any]]:
    """The tools connected for this folder, read from the program's own files and never started:
    asking the program to list them would start each one to see whether it answers. Those the
    person set up for themselves, and those a folder asks for in `.mcp.json`."""
    import json

    root = home or Path.home()
    rows: list[dict[str, Any]] = []
    try:
        mine = json.loads((root / ".claude.json").read_text())
    except (OSError, ValueError):
        mine = {}
    if isinstance(mine, dict):
        scopes = [(mine.get("mcpServers"), "set up by you")]
        projects = mine.get("projects")
        if cwd and isinstance(projects, dict) and isinstance(projects.get(cwd), dict):
            scopes.append((projects[cwd].get("mcpServers"), "set up by you for this folder"))
        for table, where in scopes:
            for name, spec in sorted((table or {}).items()) if isinstance(table, dict) else []:
                if (row := _server_row(str(name), spec, where)) is not None:
                    rows.append(row)
    if cwd:
        try:
            asked = json.loads((Path(cwd) / ".mcp.json").read_text())
        except (OSError, ValueError):
            asked = {}
        table = asked.get("mcpServers") if isinstance(asked, dict) else None
        for name, spec in sorted(table.items()) if isinstance(table, dict) else []:
            if (row := _server_row(str(name), spec, "asked for by the folder")) is not None:
                rows.append(row)
    return rows


def plugins_of(raw: bytes) -> list[dict[str, Any]]:
    """The installed plugins out of the program's JSON list: name, version, whether it is on."""
    import json

    try:
        got = json.loads(raw.decode(errors="replace"))
    except ValueError:
        return []
    items = got.get("installed", got) if isinstance(got, dict) else got
    out: list[dict[str, Any]] = []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("id") or "").split("@")[0]
        if name:
            out.append({"name": name, "version": str(item.get("version") or ""),
                        "on": item.get("enabled") is not False,
                        "from": str(item.get("marketplace") or item.get("source") or "")})
    return sorted(out, key=lambda p: p["name"])


class _Questions:
    """The five questions for a program that cannot be asked about its processes: each
    answers in words that it cannot, and `reachable` says only whether it is installed."""

    name = "program"

    def available(self) -> bool:
        return False

    async def list_sessions(
        self, *, cwd: str | None = None, include_completed: bool = False,
    ) -> list[dict[str, Any]]:
        return []

    async def who_runs(
        self, *, session_id: str | None = None, cwd: str | None = None,
        include_completed: bool = False, strict: bool = True,
    ) -> list[dict[str, Any]]:
        rows = await self.list_sessions(cwd=cwd, include_completed=include_completed)
        if session_id is None:
            return rows
        return [r for r in rows if str(r.get("sessionId") or r.get("id") or "")
                .startswith(session_id[:8])]

    async def restart(self, *, session_id: str) -> dict[str, Any]:
        return _refuse(self.name, "restart", frozenset())

    def where(self, session_id: str) -> dict[str, str]:
        return {}

    async def reachable(self) -> dict[str, Any]:
        if self.available():
            return {"reachable": True, "why": ""}
        return {"reachable": False, "why": f"{self.name} is not installed on this computer"}

    async def say(self, *, session_id: str, text: str) -> dict[str, Any]:
        return {"said": False, "why": f"{self.name} cannot be spoken to from here"}

    def waiting(self, session_id: str) -> dict[str, Any]:
        return {"needs": None}

    def answer(self, *, base: Path, request_id: str, decision: str,
               token: str) -> dict[str, Any]:
        return {"passed": False, "why": f"{self.name} takes no answers from here"}

    def waiting_questions(self, session_id: str) -> dict[str, Any] | None:
        """A program without such questions says nothing: what it asks is plain text."""
        return None

    async def answer_questions(self, *, session_id: str, id: str, answers: dict[str, str],
                               plan: str | None = None) -> dict[str, Any]:
        return {"ok": False, "detail": f"{self.name} takes no answers from here"}

    def panel(self, state: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
        return {}

    async def change_mode(self, pool: asyncpg.Pool, session: str, mode: str,
                          **how: Any) -> dict[str, Any]:
        return {"ok": False, "detail": f"The mode of a session of {self.name} cannot be "
                                       "changed from here."}

    async def is_attended(self, row: dict[str, Any]) -> bool:
        return False

    def commands(self, cwd: str | None) -> list[dict[str, str]]:
        return []

    async def cost(self, *, session_id: str, cwd: str | None = None) -> dict[str, Any]:
        return {"priced": False, "reason": f"{self.name} gives no cost from outside"}

    def limits(self, *, renders: Path | None = None, now: float | None = None,
               absent_ok: bool = False) -> dict[str, Any]:
        return {"known": False, "state": "absent",
                "why": f"{self.name} gives no limits from outside"}

    async def login(self) -> dict[str, Any]:
        return {"known": False, "why": f"{self.name} says nothing about a login from outside"}

    async def version(self, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        return {"known": False, "why": f"{self.name} says nothing about its version from outside"}

    async def update_attempt(self) -> dict[str, str] | None:
        return None

    async def newest_release(self) -> dict[str, str] | None:
        return None

    async def compact(self, *, session_id: str, keep: str = "") -> dict[str, Any]:
        return {"said": False, "why": f"A chat of {self.name} cannot be condensed from here."}

    def effort_levels(self) -> list[str]:
        return []

    async def set_effort(self, *, session_id: str, level: str) -> dict[str, Any]:
        return {"said": False, "why": "This agent's program cannot do that."}

    async def connected(self, cwd: str | None = None) -> dict[str, Any]:
        return {"known": False, "why": "This agent's program shows nothing about what is "
                                       "connected to it."}

    def condense_window(self, model: str) -> dict[str, Any]:
        return {"known": False, "why": f"{self.name} has no point of its own to condense at"}

    def set_condense_window(self, model: str, tokens: int | str | None) -> dict[str, Any]:
        return {"changed": False, "why": "This agent's program cannot do that."}

    def undo_condense_window(self) -> dict[str, Any]:
        return {"changed": False, "why": "This agent's program cannot do that."}

    async def fork_plan(self, *, session_id: str, at: str) -> dict[str, Any]:
        return {"possible": False, "why": "This agent's program cannot do that."}

    async def fork(self, *, session_id: str, at: str, repo: str, notice: Any = "",
                   model: str | None = None, before_start: Any = None) -> dict[str, Any]:
        return {"forked": False, "why": "This agent's program cannot do that."}


class ClaudeAdapter(_Questions):
    """Wraps today's existing behavior: every method below calls trigger.py's own existing
    function verbatim. No new subprocess-invocation logic lives here."""

    name = "claude"
    _available: bool | None = None

    def capabilities(self) -> frozenset[str]:
        return CAPABILITIES

    def available(self) -> bool:
        # Cached per instance: the reply lane fires on every wake, and shelling out to
        # `which` that often is real, avoidable syscall cost for a fact that cannot
        # change within one process's life (the installed binary does not move mid-run).
        if self._available is None:
            from src.config.settings import get_settings
            self._available = shutil.which(get_settings().osiris_claude_binary) is not None
        return self._available

    async def spawn(
        self, *, repo: str, prompt: str | None = None, job_dir: str | None = None,
        model: str | None = None, allowed_tools: str | None = None, name: str | None = None,
        permission_mode: str | None = None,
    ) -> dict[str, Any]:
        from src.orchestrator.trigger import _spawn_claude_bg

        extra = {"permission_mode": permission_mode} if permission_mode else {}
        await _spawn_claude_bg(repo, name=name, model=model, prompt=prompt,
                               allowed_tools=allowed_tools, **extra)
        return {"spawned": True, "repo": repo, "name": name}

    async def resume(
        self, *, repo: str, session_id: str, prompt: str | None = None,
        model: str | None = None, allowed_tools: str | None = None,
    ) -> dict[str, Any]:
        from src.orchestrator.session_record import continues_in_place
        from src.orchestrator.trigger import _clear_stale_stopped_record, _spawn_claude_bg

        # By its own record where it has one; a model that must change clears that record
        # first, or `--bg --resume` with an option would start a copy.
        if not continues_in_place(session_id, model):
            await _clear_stale_stopped_record(session_id)
        await _spawn_claude_bg(repo, model=model, prompt=prompt, allowed_tools=allowed_tools,
                               resume_session=session_id)
        return {"resumed": True, "repo": repo, "session_id": session_id}

    async def reply(
        self, *, repo: str, prompt: str, job_dir: str | None = None,
        resume_session: str | None = None, model: str | None = None,
        allowed_tools: str | None = None, spawn_parent: str | None = None,
    ) -> dict[str, Any]:
        from src.orchestrator.trigger import _spawn_claude

        await _spawn_claude(repo, prompt, job_dir=job_dir, resume_session=resume_session,
                            model=model, allowed_tools=allowed_tools,
                            spawn_parent=spawn_parent)
        return {"replied": True, "repo": repo, "job_dir": job_dir,
                "resume_session": resume_session}

    async def list_sessions(
        self, *, cwd: str | None = None, include_completed: bool = False,
    ) -> list[dict[str, Any]]:
        from src.orchestrator.trigger import _claude_agents_json

        return await _claude_agents_json(cwd=cwd, include_completed=include_completed)

    async def stop(
        self, *, session_id: str | None = None, pid: int | None = None,
    ) -> dict[str, Any]:
        from src.orchestrator.trigger import _real_kill_pid

        if session_id is None and pid is None:
            return {"error": "adapter 'claude' stop needs session_id or pid"}
        if pid is not None:
            await _real_kill_pid(pid, session_id)
            return {"stopped": True, "session_id": session_id, "pid": pid}
        # session_id only, no pid on hand: use the harness-aware stop path only.
        # Never fall through to _real_kill_pid's own SIGTERM branch with a
        # fabricated pid.
        assert session_id is not None  # guaranteed by the guard above (pid is None here)
        try:
            proc = await asyncio.create_subprocess_exec(
                "claude", "stop", session_id,
                stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            ok = await proc.wait() == 0
        except OSError as exc:
            return {"error": f"adapter 'claude' stop failed to exec: {exc}, and no pid "
                             "was given for a SIGTERM fallback"}
        if ok:      # its record stays: it is continued by it, and its files stay
            return {"stopped": True, "session_id": session_id}
        return {"error": f"claude stop {session_id!r} exited non-zero and no pid was given "
                         "for a SIGTERM fallback"}

    async def materialize(
        self, *, pool: asyncpg.Pool, anchor_sid: str, dest: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        from src.ingest.soul_store import SoulStore

        return await SoulStore(pool).rematerialize_to_disk(
            anchor_sid, dest=dest, force=force)

    async def who_runs(
        self, *, session_id: str | None = None, cwd: str | None = None,
        include_completed: bool = False, strict: bool = True,
    ) -> list[dict[str, Any]]:
        """The rows of the program's own list of running sessions; with a session id only
        the row of that session. With `strict` an unreadable list raises
        HarnessListUnreadable: it is not an answer of nobody; without it, it reads as []."""
        from src.orchestrator import trigger

        ask: Any = trigger._claude_agents_json_strict if strict else trigger._claude_agents_json
        rows: list[dict[str, Any]] = await ask(
            **({"cwd": cwd} if cwd else {}),
            **({"include_completed": True} if include_completed else {}))
        if session_id is None:
            return rows
        return [r for r in rows if str(r.get("sessionId") or r.get("id") or "")
                .startswith(session_id[:8])]

    async def restart(self, *, session_id: str) -> dict[str, Any]:
        """The program's own restart: same session, model and permissions, and nothing is
        spent until somebody speaks to it. It would also cut off a session that runs."""
        from src.orchestrator.trigger import outside_our_service

        try:
            proc = await asyncio.create_subprocess_exec(
                *outside_our_service(), *restart_argv(session_id), start_new_session=True,
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT)
        except OSError as exc:
            return {"restarted": False, "why": str(exc)}
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), 30)
        except TimeoutError:
            return {"restarted": False, "why": "Claude Code did not answer within 30 seconds"}
        return {"restarted": proc.returncode == 0,
                "why": out.decode(errors="replace").strip()[-300:]}

    def where(self, session_id: str) -> dict[str, str]:
        """The folder the program keeps for the session, and what to type to look at it."""
        return {"folder": str(job_folder(session_id[:8])), "attach": attach_command(session_id)}

    async def reachable(self) -> dict[str, Any]:
        """Installed, and its list of sessions can be read. Neither is guessed."""
        if not self.available():
            return {"reachable": False, "why": "Claude Code is not installed on this computer"}
        from src.orchestrator.trigger import HarnessListUnreadable

        try:
            await self.who_runs()
        except HarnessListUnreadable as exc:
            return {"reachable": False, "why": str(exc)}
        return {"reachable": True, "why": ""}

    async def say(self, *, session_id: str, text: str, command: bool = False) -> dict[str, Any]:
        """Say `text` to a running session as its next turn. A command of the program (the
        condensing word, how hard to think) says so; any other text arrives as words."""
        job = await find_job({session_id, session_id[:8]}) if session_id else None
        if job is None:
            return {"said": False, "why": NOT_RUNNING}
        if text[:1] == "!" and not command:
            return {"said": False, "why": SHELL_REFUSED}
        if not await speak(job, text, command=command):
            return {"said": False, "why": "Claude Code did not take the message."}
        return {"said": True, "why": ""}

    def waiting(self, session_id: str) -> dict[str, Any]:
        """What the session says it is waiting for, if anything."""
        return {"needs": needs_of(session_id)}

    def answer(self, *, base: Path, request_id: str, decision: str,
               token: str) -> dict[str, Any]:
        """Pass on an answer to a question the session stopped to ask."""
        how, said = pass_answer(base, request_id, decision, token)
        return {"passed": how == "passed", "how": how, "said": said}

    def waiting_questions(self, session_id: str) -> dict[str, Any] | None:
        from src.orchestrator import question_way

        return question_way.waiting(session_id)

    async def answer_questions(self, *, session_id: str, id: str, answers: dict[str, str],
                               plan: str | None = None) -> dict[str, Any]:
        from src.orchestrator import question_way

        return await question_way.answer(session_id, id, answers, plan)

    def panel(self, state: dict[str, Any], row: dict[str, Any] | None) -> dict[str, Any]:
        """Its mode, model and effort, read from what the program leaves on disk."""
        from src.orchestrator import harness_panel

        return harness_panel.read(state, row)

    async def change_mode(self, pool: asyncpg.Pool, session: str, mode: str,
                          **how: Any) -> dict[str, Any]:
        from src.orchestrator import agent_mode

        return await agent_mode.change(pool, session, mode, **how)

    async def is_attended(self, row: dict[str, Any]) -> bool:
        from src.orchestrator.agent_acts import _name

        return await asyncio.to_thread(someone_attached, row, _name(row))

    def commands(self, cwd: str | None) -> list[dict[str, str]]:
        from src.orchestrator import slash

        return slash.commands(cwd, harness="claude")

    async def cost(self, *, session_id: str, cwd: str | None = None) -> dict[str, Any]:
        """Never a guess: the program's list carries no cost, so a session is unpriced until it
        does, and a real number is passed on if it ever appears."""
        for row in await self.who_runs(cwd=cwd, include_completed=True, strict=False):
            if row.get("sessionId") == session_id or row.get("id") == session_id[:8]:
                cost = row.get("cost_usd") or row.get("total_cost_usd")
                if cost is not None:
                    return {"priced": True, "cost_usd": cost}
                return {"priced": False,
                        "reason": "claude agents --json carries no cost field for this session",
                        "session_row": row}
        return {"priced": False, "reason": "session not found in claude agents --json"}

    def limits(self, *, renders: Path | None = None, now: float | None = None,
               absent_ok: bool = False) -> dict[str, Any]:
        """The plan's 5 hour and 7 day use (whole percent) and when each window starts over (ISO,
        or None when the status line did not carry it), from the newest line any session drew.
        Where the use is not known the answer says why and in which way: "absent" (this
        computer never had a report: said only when `absent_ok`) or "unreadable" (it should have,
        and has not lately). A number is never made up, and one older than a few hours is not
        given as current."""
        import json
        import time
        from datetime import UTC, datetime

        from src.orchestrator import agent_status

        def unknown(state: str, why: str) -> dict[str, Any]:
            return {"known": False, "state": state, "why": why}

        def iso(ts: float | None) -> str | None:
            return datetime.fromtimestamp(ts, UTC).isoformat() if ts else None

        folder = renders or agent_status.RENDERS
        now = now or time.time()
        not_recorded = "The plan's use is not being recorded on this computer."
        try:
            files = sorted(folder.glob("*.json"), key=lambda p: p.stat().st_mtime,
                           reverse=True)[:40]
        except FileNotFoundError:
            if absent_ok:   # only where the plan was never reported from; else it is said
                return unknown("absent", "no plan reports here")
            return unknown("unreadable", not_recorded)
        except OSError:
            return unknown("unreadable", not_recorded)
        if not files and absent_ok:
            return unknown("absent", "no plan reports here")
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
            return unknown("unreadable", "No session has reported the plan's use yet.")
        if now - newest["at"] > LIMITS_FRESH:
            return unknown("unreadable",
                           "The plan's use was last reported hours ago, so it is not shown.")

        def reset(key: str) -> str | None:
            value = (newest["resets"].get(key) or {}).get("resets_at") if newest else None
            return iso(float(value)) if isinstance(value, int | float) and value > 0 else None

        return {"known": True, "five_hour": newest["five_hour"], "seven_day": newest["seven_day"],
                "five_hour_resets": reset("five_hour"), "seven_day_resets": reset("seven_day")}

    async def login(self) -> dict[str, Any]:
        """Whether the login is in force and when it ends, as the program itself says."""
        import json

        from src.orchestrator import programs

        try:
            raw = await programs.printed(*auth_status_argv(), limit=20)
            got = json.loads(raw.decode(errors="replace"))
        except (OSError, TimeoutError, ValueError) as exc:
            return {"known": False, "why": f"Claude Code did not say: {exc}"}
        if not isinstance(got, dict) or "loggedIn" not in got:
            return {"known": False, "why": "Claude Code gave an answer that is not understood"}
        return {"known": True, "logged_in": bool(got["loggedIn"]),
                "expires": got.get("loginExpiresAt") or None, "why": ""}

    async def newest_release(self) -> dict[str, str] | None:
        channel = update_channel()
        got = await asyncio.to_thread(read_newest_release, channel)
        return {"version": got, "channel": channel} if got else None

    async def version(self, rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """The version a start picks, the versions on the computer, which running sessions are
        on an older one, and (from `doctor`, slow, so asked only here) the last try to update."""
        installed = installed_versions()
        current = current_version()
        newest = installed[-1] if installed else None
        older: list[dict[str, Any]] = []
        for row in rows or []:
            pid = row.get("pid")
            seen = version_of_process(int(pid)) if isinstance(pid, int) else None
            if seen and newest and _version_key(seen) < _version_key(newest):
                older.append({"id": row.get("id"), "name": row.get("name"), "version": seen})
        return {"known": bool(installed or current), "current": current, "newest": newest,
                "installed": installed, "older": older, "why": ""}

    async def compact(self, *, session_id: str, keep: str = "") -> dict[str, Any]:
        """Ask a running session to condense its chat now, keeping what `keep` says."""
        return await self.say(
            session_id=session_id, text=f"/compact {keep}".strip(), command=True)

    def effort_levels(self) -> list[str]:
        return list(EFFORT_LEVELS)

    async def set_effort(self, *, session_id: str, level: str) -> dict[str, Any]:
        """Ask a running session to think at this level from its next turn on."""
        if level not in EFFORT_LEVELS:
            return {"said": False, "why": "That is not a level it has."}
        return await self.say(session_id=session_id, text=f"/effort {level}", command=True)

    async def connected(self, cwd: str | None = None) -> dict[str, Any]:
        """The tools and plugins of this program on this computer. Tools are read from files
        (nothing is started to ask); plugins from the program's own list."""
        from src.orchestrator import programs

        tools = await asyncio.to_thread(servers_of, cwd)
        plugins: list[dict[str, Any]] = []
        why = ""
        try:
            plugins = plugins_of(await programs.printed(
                *plugin_list_argv(), limit=_PLUGIN_LIST_SECONDS))
        except (OSError, TimeoutError):
            why = "The list of plugins could not be read just now."
        return {"known": True, "tools": tools, "plugins": plugins, "why": why}

    def condense_window(self, model: str) -> dict[str, Any]:
        return condense_window_of(model)

    def set_condense_window(self, model: str, tokens: int | str | None) -> dict[str, Any]:
        return set_condense_window_of(model, tokens)

    def undo_condense_window(self) -> dict[str, Any]:
        return undo_condense_window_of()

    async def fork_plan(self, *, session_id: str, at: str) -> dict[str, Any]:
        """Where a copy from the message `at` would end, without making anything: {possible,
        ended_at, inside_turn} or {possible: False, why}."""
        path = await asyncio.to_thread(self._chat_file, session_id)
        if isinstance(path, str):
            return {"possible": False, "why": path}
        import re

        from src.orchestrator import transcript_cut

        place = re.match(r"^(\d+)(?:\.(\d+|r))?$", at or "")
        if place is None:
            return {"possible": False, "why": "That is not a message of this chat."}
        try:
            cut = await asyncio.to_thread(
                transcript_cut.cut_at_free_line if place.group(2) == "r"
                else transcript_cut.cut_after_turn, path, int(place.group(1)))
        except transcript_cut.CannotCut as exc:
            return {"possible": False, "why": str(exc)}
        return {"possible": True, "ended_at": cut.ended_at, "inside_turn": cut.inside_turn}

    @staticmethod
    def _chat_file(session_id: str) -> Path | str:
        """Where the chat's file is (never read whole: chats reach hundreds of megabytes)."""
        from src.orchestrator import conversation

        state = conversation.find_job(session_id[:8]) or conversation.find_job(session_id)
        path = conversation.find_transcript(state) if state else None
        if path is None:
            # the program no longer lists it (taken out with Remove): its chat file is still there
            path = conversation.newest_copy(conversation.PROJECTS, f"{session_id[:8]}*.jsonl")
        if path is None or not path.is_file():
            return "This chat was not kept where it can be copied from."
        return path

    async def fork(self, *, session_id: str, at: str, repo: str, notice: Any = "",
                   model: str | None = None, before_start: Any = None) -> dict[str, Any]:
        """A new chat made of the first part of this one: the chat file is cut at the end of the
        turn of the message `at` (the page's id for it, "<place in the file>.<n>") and written as
        the file of a new session, which is started with `notice` as its first words (or a
        function of the cut that makes them once the copy is checked). Nothing of the first chat
        is touched. Refused in words where the file is not there or the turn has not finished.
        `before_start(cut)` is awaited once the copy is written and checked, before anything
        starts (the running chat is stopped there); it returns None to go on, or a reason in
        words, which leaves the copy unused and says so."""
        import re
        import uuid

        from src.orchestrator import transcript_cut

        found = re.match(r"^(\d+)(?:\.(\d+|r))?$", at or "")
        path = await asyncio.to_thread(self._chat_file, session_id)
        if found is None or isinstance(path, str):
            return {"forked": False, "why": path if isinstance(path, str)
                    else "That is not a message of this chat."}
        try:
            cut = await asyncio.to_thread(
                transcript_cut.cut_at_free_line if found.group(2) == "r"
                else transcript_cut.cut_after_turn, path, int(found.group(1)))
        except transcript_cut.CannotCut as exc:
            return {"forked": False, "why": str(exc)}
        new_id = str(uuid.uuid4())
        target = path.with_name(f"{new_id}.jsonl")
        await asyncio.to_thread(transcript_cut.copy_of, path, cut, path.stem, new_id, target)
        if before_start is not None and (stop := await before_start(cut)):
            return {"forked": False, "why": str(stop), "file": str(target)}
        try:
            words = await notice(cut) if callable(notice) else notice
            await self.resume(repo=repo, session_id=new_id, prompt=words or None, model=model)
        except Exception as exc:  # noqa: BLE001 - the program said no: the copy stays, the reason is said
            return {"forked": False, "why": f"Claude Code did not start the copy: {exc}",
                    "file": str(target)}
        return {"forked": True, "session_id": new_id, "inside_turn": cut.inside_turn,
                "ended_at": cut.ended_at, "lines": cut.lines, "file": str(target)}

    async def update_attempt(self) -> dict[str, str] | None:
        """The last try to update, as `doctor` prints it (it needs a terminal: it is given one)."""
        from src.orchestrator import programs

        try:
            raw = await programs.printed(
                "script", "-qc", f"{PROGRAM} doctor", "/dev/null", limit=45)
        except (OSError, TimeoutError):
            return None
        return last_update_attempt(raw.decode(errors="replace"))


async def find_job(ids: set[str]) -> dict[str, Any] | None:
    """The program's own record of a running session by any of these names, or None."""
    from src.ingest.harness import claude_daemon

    return await claude_daemon.job_for(ids)


def asks_a_person(job: dict[str, Any]) -> bool:
    """Does this session wait for a person's answer to a question with choices? Any words typed
    into it then count as that answer (tried), so nobody but the person may type there."""
    import json

    session = str(job.get("short") or "") or str(job.get("sessionId") or "")[:8]
    try:
        state = json.loads((job_folder(session) / "state.json").read_text())
    except (OSError, ValueError):
        return False
    # `block` is there only while the question waits; `state` may still say "working"
    block = state.get("block") if isinstance(state, dict) else None
    return isinstance(block, dict) and bool(block.get("questions"))


async def speak(job: dict[str, Any], text: str, *, person: bool = False,
                command: bool = False) -> bool:
    """Say `text` to a running session as its next turn. True only when the program took it.
    While the session waits for a person's answer only the person's own words (`person`) go in:
    a letter or a word of Osiris's would be taken for the answer."""
    from src.ingest.harness import claude_daemon

    if not person and await asyncio.to_thread(asks_a_person, job):
        return False
    return await claude_daemon.reply(job, text, command=command)


async def order(job: dict[str, Any], text: str) -> bool:
    """Say a command of Osiris's own to a running session (its condensing after the hand-over).
    Only for texts Osiris writes itself: whatever comes from somebody else goes by `speak`."""
    return await speak(job, text, command=True)


def needs_of(session: str) -> str | None:
    """What the program says a session needs, from the session's own state file: one line, no
    details."""
    import json

    try:
        state = json.loads((job_folder(session) / "state.json").read_text())
    except (OSError, ValueError):
        return None
    said = state.get("needs")
    return str(said)[:300] if said else None


def plan_words(file: str) -> str:
    """The plan a session handed in, from the file the program keeps it in; "" if it has none."""
    home, path = Path.home() / ".claude" / "plans", Path(file)
    try:
        if file and path.suffix == ".md" and path.resolve().parent == home.resolve():
            return path.read_text(errors="replace")[:200_000]
    except OSError:
        pass
    return ""


def pass_answer(base: Path, rid: str, decision: str, token: str) -> tuple[str, str]:
    """Hand one answer, `allow` or `deny`, to the session that asks under `rid`, in the file the
    program's hook reads. The first answer stands: a second window cannot change it. Returns
    ("passed", "") or ("already", what the first said) or ("failed", why)."""
    import os

    target = base / "answers" / rid
    # a file of its own: a second window never touches it
    tmp = base / "answers" / f"{rid}.{os.getpid()}.{token}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(decision)
        try:
            os.link(tmp, target)
        except FileExistsError:
            tmp.unlink(missing_ok=True)
            try:
                first = target.read_text().strip()
            except OSError:   # the session already took it
                first = decision
            return "already", first
        tmp.unlink(missing_ok=True)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        return "failed", str(exc)
    return "passed", ""


def someone_attached(row: dict[str, Any], name: str) -> bool:
    """Is a person looking at this session through `claude attach` in a terminal right now?
    Reads the computer's process list; call it off the event loop."""
    ids = {str(row.get("id") or ""), str(row.get("sessionId") or "")[:8],
           str(row.get("name") or "")} - {""}
    for cmdline in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            argv = cmdline.read_bytes().split(b"\0")
        except OSError:
            continue
        words = [a.decode(errors="replace") for a in argv if a]
        if "attach" in words and any(Path(w).name == PROGRAM for w in words[:3]):
            if any(w in ids or w == name for w in words[words.index("attach") + 1:]):
                return True
    return False


def runs(row: dict[str, Any] | None) -> bool:
    """Is there a living process behind this row of the program's list? The one answer to "is it
    running" for the agent list, the head, the Map, the counts at the foot, Start, Stop and the way
    a message goes. The program keeps an agent in its list after the computer restarted, with the
    state it last wrote (waiting for an answer, at work), and only then leaves its process out."""
    return bool(row and row.get("pid"))


NOT_RUNNING = "It is not running, so nothing was sent. Start it first."


async def roster_strict() -> list[dict[str, Any]]:
    """Every running session of Claude Code, or HarnessListUnreadable when the list cannot be
    read (which is no answer of nobody). The default of every page that lists bodies."""
    return await ClaudeAdapter().who_runs()


async def roster_open() -> list[dict[str, Any]]:
    """The same, reading as [] when the list cannot be read: for the census, which only
    wants a roster and never stops for lack of one."""
    return await ClaudeAdapter().who_runs(strict=False)


_DSH_CAPABILITIES = frozenset({"list_sessions"})
_DSH_CAPABILITIES_WITH_PROFILE = frozenset({"list_sessions", "spawn", "resume"})


class DshAdapter(_Questions):
    """list_sessions is always real, built on DshSessionAdapter.enumerate(). spawn/resume
    are the clearest example of graceful degradation in this module, but are no longer
    an unconditional refusal: dsh's own launcher forwards everything after its own flags
    verbatim to a user-configured profile app. There is no universal dsh spawn command
    the way `claude --bg` or `crush run` are, only whatever profile an operator has
    actually set up for headless task execution. `osiris_dsh_profile` empty (the
    default) keeps refusing both by name, honestly, exactly as before; set it and
    spawn/resume become real, using `osiris_dsh_resume_flag` verbatim, never a guessed
    or hardcoded profile name or resume flag."""

    name = "dsh"

    def capabilities(self) -> frozenset[str]:
        # Dynamic, unlike every sibling adapter's static declaration, because whether
        # spawn/resume are real here depends on operator configuration, not on code
        # that exists unconditionally. Declaring them always would be exactly the kind
        # of false capability claim this module's design is meant to avoid.
        from src.config.settings import get_settings

        if get_settings().osiris_dsh_profile:
            return _DSH_CAPABILITIES_WITH_PROFILE
        return _DSH_CAPABILITIES

    def available(self) -> bool:
        from src.ingest.harness.dsh import _dsh_sessions
        return _dsh_sessions().is_dir()

    async def spawn(
        self, *, repo: str, prompt: str | None = None, job_dir: str | None = None,
        model: str | None = None, allowed_tools: str | None = None, name: str | None = None,
        permission_mode: str | None = None,
    ) -> dict[str, Any]:
        from src.config.settings import get_settings

        profile = get_settings().osiris_dsh_profile
        if not profile:
            return _refuse(self.name, "spawn", self.capabilities())
        if not prompt:
            return {"error": "adapter 'dsh' spawn needs a prompt"}
        cmd = ["dsh", "--profile", profile, prompt]
        # Fire-and-forget, same discipline as CrushAdapter's own spawn: an arq timeout
        # that once awaited a live billing subprocess wedged the worker. This confirms
        # only that the command was issued, never that it completed.
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=repo, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
        except OSError as exc:
            return {"error": f"adapter 'dsh' spawn failed to exec: {exc}"}
        return {"spawned": True, "repo": repo, "pid": proc.pid, "profile": profile}

    async def resume(
        self, *, repo: str, session_id: str, prompt: str | None = None,
        model: str | None = None, allowed_tools: str | None = None,
    ) -> dict[str, Any]:
        from src.config.settings import get_settings

        profile = get_settings().osiris_dsh_profile
        if not profile:
            return _refuse(self.name, "resume", self.capabilities())
        resume_flag = get_settings().osiris_dsh_resume_flag
        cmd = ["dsh", "--profile", profile, resume_flag, session_id]
        if prompt:
            cmd.append(prompt)
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=repo, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
        except OSError as exc:
            return {"error": f"adapter 'dsh' resume failed to exec: {exc}"}
        return {"resumed": True, "repo": repo, "session_id": session_id,
                "pid": proc.pid, "profile": profile}

    async def reply(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "reply", self.capabilities())

    async def list_sessions(
        self, *, cwd: str | None = None, include_completed: bool = False,
    ) -> list[dict[str, Any]]:
        from src.ingest.harness.dsh import DshSessionAdapter

        return [
            {"id": loc.session_id, "anchor_sid": loc.anchor_sid, "cwd": loc.cwd,
             "project": loc.project, "harness": "dsh", "anchored": loc.anchored}
            for loc in DshSessionAdapter().enumerate()
        ]

    async def stop(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "stop", self.capabilities())

    async def materialize(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "materialize", self.capabilities())


class _StubAdapter(_Questions):
    """Crush and Cursor: declared, nothing built. capabilities() is the empty set, so
    every caller refuses by name until a real implementation lands, rather than
    silently no-op'ing."""

    name = "stub"

    def capabilities(self) -> frozenset[str]:
        return frozenset()

    def available(self) -> bool:
        return False

    async def spawn(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "spawn", self.capabilities())

    async def resume(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "resume", self.capabilities())

    async def reply(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "reply", self.capabilities())

    async def list_sessions(
        self, *, cwd: str | None = None, include_completed: bool = False,
    ) -> list[dict[str, Any]]:
        return []

    async def stop(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "stop", self.capabilities())

    async def materialize(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "materialize", self.capabilities())


_CRUSH_CAPABILITIES = frozenset({"spawn", "list_sessions", "materialize"})


class CrushAdapter(_Questions):
    """Real spawn and list_sessions on crush's own CLI; resume/reply/stop refuse by
    name, matching DshAdapter's own narrower-than-full-parity shape."""

    name = "crush"
    _available: bool | None = None

    def capabilities(self) -> frozenset[str]:
        return _CRUSH_CAPABILITIES

    def available(self) -> bool:
        if self._available is None:
            from src.config.settings import get_settings
            self._available = shutil.which(get_settings().osiris_crush_binary) is not None
        return self._available

    async def spawn(
        self, *, repo: str, prompt: str | None = None, job_dir: str | None = None,
        model: str | None = None, allowed_tools: str | None = None, name: str | None = None,
        permission_mode: str | None = None,
    ) -> dict[str, Any]:
        if not prompt:
            return {"error": "adapter 'crush' spawn needs a prompt"}
        cmd = ["crush", "run"]
        if model:
            cmd += ["--model", model]
        cmd.append(prompt)
        # Fire-and-forget, same discipline as trigger.py's own _spawn_claude: an arq
        # timeout that once awaited a live billing subprocess wedged the worker. This
        # confirms only that the command was issued, never that it completed.
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd, cwd=repo, stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL)
        except OSError as exc:
            return {"error": f"adapter 'crush' spawn failed to exec: {exc}"}
        return {"spawned": True, "repo": repo, "pid": proc.pid}

    async def resume(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "resume", self.capabilities())

    async def reply(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "reply", self.capabilities())

    async def list_sessions(
        self, *, cwd: str | None = None, include_completed: bool = False,
    ) -> list[dict[str, Any]]:
        if cwd is None:
            return []
        # cwd= on the subprocess, never a --cwd flag (see this module's own docstring:
        # the flag is a live-confirmed no-op for `session list`, silently returning []
        # instead of the real on-disk rows).
        try:
            proc = await asyncio.create_subprocess_exec(
                "crush", "session", "list", "--json", cwd=cwd,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            out, _stderr = await proc.communicate()
        except OSError:
            return []
        try:
            rows = json.loads(out.decode() or "[]")
        except (json.JSONDecodeError, UnicodeDecodeError):
            return []
        return rows if isinstance(rows, list) else []

    async def stop(self, **_kwargs: Any) -> dict[str, Any]:
        return _refuse(self.name, "stop", self.capabilities())

    async def materialize(
        self, *, pool: asyncpg.Pool, anchor_sid: str, dest: str | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Crush's own materialize implementation, filling the gap that was left refusing
        until a verbatim-ingest reader existed for crush sessions (ingest_crush_session
        is that reader). Unlike ClaudeAdapter's byte-exact file rewrite, there is no
        single crush.db a session "belongs" to reconstruct: one db holds many sessions,
        and SQLite files carry no meaningful byte-exact target anyway (page
        layout/vacuum state, not content). `dest` names the target crush.db to write
        the session's `sessions`/`messages` rows into, created fresh (real crush
        schema) if it doesn't exist yet, never a rewrite of whatever db the session
        originally lived in. Reads the canonical rows soul_store stored
        (`SoulStore._all_raw_lines`, harness='crush') and `json.loads`s each back into
        a row dict, the exact inverse of `_crush_line_bytes`'s `json.dumps`.

        `force=False` (default) refuses to overwrite a session id already present at
        `dest`; `force=True` deletes both its `messages` rows and its `sessions` row
        explicitly, never relying on `ON DELETE CASCADE` alone: SQLite does not
        enforce foreign keys on a connection unless `PRAGMA foreign_keys = ON` is set
        (confirmed live: the FK clause is schema documentation only without it), so a
        cascade-only delete would silently orphan the old messages and collide on
        their still-live `id` primary keys on the very next insert. A real `crush`
        install can open the written file and read the session back; this is a
        genuine restore, not an export in some other shape."""
        from src.ingest.soul_store import SoulStore

        if dest is None:
            return {"error": "adapter 'crush' materialize needs dest (a target crush.db "
                             "path)"}
        store = SoulStore(pool)
        lines = await store._all_raw_lines("crush", anchor_sid)
        if lines is None:
            return {"error": f"no soul_lines ingested for {anchor_sid!r}, nothing to "
                             "materialize"}
        rows = [json.loads(line) for line in lines]
        session_id = rows[0]["session_id"] if rows else None
        if not session_id:
            return {"error": f"{anchor_sid!r}'s stored rows carry no session_id, cannot "
                             "materialize"}

        def _write() -> dict[str, Any]:
            import sqlite3
            from pathlib import Path

            target = Path(dest)
            target.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(target))
            try:
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS sessions ("
                    " id TEXT PRIMARY KEY, parent_session_id TEXT, title TEXT NOT NULL,"
                    " message_count INTEGER NOT NULL DEFAULT 0,"
                    " prompt_tokens INTEGER NOT NULL DEFAULT 0,"
                    " completion_tokens INTEGER NOT NULL DEFAULT 0,"
                    " cost REAL NOT NULL DEFAULT 0.0,"
                    " updated_at INTEGER NOT NULL, created_at INTEGER NOT NULL,"
                    " summary_message_id TEXT, todos TEXT)")
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS messages ("
                    " id TEXT PRIMARY KEY, session_id TEXT NOT NULL, role TEXT NOT NULL,"
                    " parts TEXT NOT NULL DEFAULT '[]', model TEXT,"
                    " created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL,"
                    " finished_at INTEGER, provider TEXT,"
                    " is_summary_message INTEGER DEFAULT 0 NOT NULL,"
                    " FOREIGN KEY (session_id) REFERENCES sessions (id) "
                    "   ON DELETE CASCADE)")
                existing = conn.execute(
                    "SELECT 1 FROM sessions WHERE id=?", (session_id,)).fetchone()
                if existing is not None:
                    if not force:
                        conn.close()
                        return {"error": f"refused: session {session_id!r} already "
                                         f"exists at {dest}, pass force=True to "
                                         "overwrite"}
                    conn.execute(
                        "DELETE FROM messages WHERE session_id=?", (session_id,))
                    conn.execute("DELETE FROM sessions WHERE id=?", (session_id,))
                created_ats = [r["created_at"] for r in rows if r.get("created_at")]
                updated_ats = [r["updated_at"] for r in rows if r.get("updated_at")]
                conn.execute(
                    "INSERT INTO sessions (id, title, message_count, updated_at, "
                    " created_at) VALUES (?,?,?,?,?)",
                    (session_id, f"materialized from soul_lines ({anchor_sid})",
                     len(rows), max(updated_ats) if updated_ats else 0,
                     min(created_ats) if created_ats else 0))
                conn.executemany(
                    "INSERT INTO messages (id, session_id, role, parts, model, "
                    " provider, created_at, updated_at, finished_at, "
                    " is_summary_message) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    [(r["id"], r["session_id"], r["role"], r["parts"], r.get("model"),
                      r.get("provider"), r.get("created_at"), r.get("updated_at"),
                      r.get("finished_at"), int(r.get("is_summary_message") or 0))
                     for r in rows])
                conn.commit()
            finally:
                conn.close()
            return {"written": dest, "session_id": session_id, "messages": len(rows)}

        return await asyncio.to_thread(_write)


class CursorAdapter(_StubAdapter):
    name = "cursor"


_ADAPTER_CLASSES: dict[str, type[ProcessAdapter]] = {
    "claude": ClaudeAdapter, "dsh": DshAdapter, "crush": CrushAdapter,
    "cursor": CursorAdapter,
}
_AUTO_ORDER = ("claude", "dsh", "crush", "cursor")


def resolve_process_adapter(settings: Any = None) -> ProcessAdapter:
    """'auto' (default): the first available() adapter in [claude, dsh, crush, cursor]
    order. Naming one explicitly forces it even when unavailable; every capability then
    refuses by name (via each adapter's own capability check) instead of silently
    falling through to a harness nobody asked for. An unknown name gets the same
    treatment as 'auto' finding nothing: it falls back to ClaudeAdapter, this system's
    own long-standing default, rather than raising on a typo'd setting."""
    from src.config.settings import get_settings

    st = settings or get_settings()
    pin = (getattr(st, "osiris_harness_adapter", "auto") or "auto").strip().lower()
    if pin != "auto" and pin in _ADAPTER_CLASSES:
        return _ADAPTER_CLASSES[pin]()
    for candidate in _AUTO_ORDER:
        adapter = _ADAPTER_CLASSES[candidate]()
        if adapter.available():
            return adapter
    return ClaudeAdapter()
