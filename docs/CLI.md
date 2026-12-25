<!-- topic: operations -->

# The `osiris` CLI

This CLI and the MCP tool surface are the only two supported ways to operate this
system: the MCP tools for an agent, this CLI for a human at a terminal. Deploy tooling
is meant to be a first-class step, not a raw asyncpg heredoc; graph navigation is meant
to be a complete, cheap CLI/MCP surface, not something you fall back to raw SQL for.
Neither entry point is ever a hand-rolled `python -c` script or a raw `psql` session.
If a task needs one of those, that's a gap in this surface, not something to route
around.

Installed via `uv sync`: `pyproject.toml`'s `[project.scripts]` entry makes `osiris` a
real console-script in `.venv/bin/`, not something you run with `python -m` from a
specific directory. Every subcommand below works from any directory, including outside
the repository. Where a command does care about a specific checkout (`osiris deploy`,
see below), that's because the operation is inherently about that checkout, the same
way `git status` only means something once you're inside a repo. This is not the
working-directory bug this CLI otherwise avoids: see `src/config/dev_env.py`. A bare
invocation with no `DATABASE_URL` exported targets the real development instance,
never a silent, wrong production default.

Every subcommand follows the same principle: an error names the next step. A dead
daemon says which unit to check; an ambiguous handle lists the candidates; a refusal
says what to fix. None of them print a raw Python traceback for a condition the CLI
can see coming.

Running `osiris` with no arguments prints a helpful entry point instead of an error
dump: it shows the newcomer path as two copy-pasteable lines, groups every command by
what you're trying to do rather than alphabetically, and states plainly that there is
no separate project-creation command beyond `osiris new` itself. The exit code stays
`2` (a real usage condition, no command was given); only the text changed. Every
subcommand's own `--help` ends with at least one worked, realistic invocation.

The two commands worth memorizing: `osiris new <handle>` then `osiris launch
<handle>`, enough to get a working, independent instance running. See `osiris new`
below; everything else on this page is discoverable when you need it, not something to
hold in memory in advance.

`--actor` defaults to `console` (one of the operator-actor sentinels in
`src.orchestrator.seats._OPERATOR_ACTORS`) on every command below that also exists as
an MCP tool. A raw terminal call already carries operator authority by construction:
there's no MCP round-trip and no borrowed agent identity, so typing `--actor` by hand
normally adds no information. Pass it explicitly only to attribute an action to
someone or something else.

Consistency with the MCP surface is an enforced invariant, not just a convention:
`tests/test_cli_mcp_parity.py` walks both the argparse structure here and the live MCP
tool registry, and fails the test suite if any shared command's name or parameters
drift apart without an explicit, reasoned allowlist entry. If you're renaming or
re-parameterizing a command below, that test, not this file, is what catches it first.

## `osiris new <handle> [path] [--project P] [--model M] [--actor <who>]`

One of the two commands worth memorizing: this lets a person found an independent,
self-managed project from memory, without notes. It founds a self-managed seat: a Seat
with no `managed_by` edge at all, ever, not a flag but the literal absence of that
edge. (This mirrors how self-managed seats have actually come into being in practice:
self-claimed, then given an identity office, then, once live, self-declaring their own
`governs` edge, with no minting agent and no manager ever involved.) It composes the
same primitives `mint-seat` does (`ensure_seat`, the office scaffold) rather than
reimplementing them; see `mintseat.found_seat`.

One call does all of the following: create the code workspace directory if it doesn't
exist (`path`, defaulting to `~/code/<handle>`; no git repo required, since a seat's
office is already routinely a bare, non-repo folder that mounts fine, and project
resolution reads a `.osiris` pin or a bare folder name, never git); write that
workspace's own `.osiris` pin (`project` defaults to `handle`); mint the seat;
scaffold its identity office at the standard `~/.osiris/seats/<handle>/` location
(distinct from the workspace: agents sit at `~/.osiris/seats/<handle>/`, code stays in
the repositories they govern); and bind the workspace to the new seat so `osiris
launch` spawns into the code, never the identity office. It prints the exact `osiris
launch <handle>` line, so the second command never needs remembering either.

**Does not create a `governs` edge.** In practice, self-managed seats have come to
life through self-claim, then an identity office, then, once actually live, a
self-issued charter; inventing a `governs` fact on an unlaunched seat's behalf would go
beyond what this command has standing to assert. The scaffolded `CLAUDE.md` already
tells a fresh, self-managed seat that its first act is `charter(repos=[...])` naming
its own project, in its own voice, once live.

Idempotent: a handle that already names a living, already self-managed seat converges
(fills in whatever's missing, mints nothing new); a handle already managed by someone
else refuses (`osiris new` founds independence, it does not strip an existing
manager); a near-miss handle refuses the same way `mint-seat`'s own fresh path does.

**Not on the MCP surface, deliberately, and not an inconsistency with the rule above
that CLI and MCP commands stay in sync:** the MCP-only `walk_in` command is for a mind
that already exists, naming itself, a self-act. `osiris new` is an operator founding a
seat for a mind that does not exist yet, then launching into it. Different actor,
different precondition, different moment: two genuinely different actions can carry
two different names without breaking the "one action, one name" rule.

## `osiris attach <handle>`

Attach to a seat's live PTY session: the interactive replacement for the raw
`.venv/bin/python -m src.manager.attach "[OS] <handle>"` invocation this CLI retired.
Give it the bare handle (case-insensitive); it asks the manager daemon
(`osiris-manager`, over its control socket) for the live session roster and matches
your handle against the window name's own `[TAG] Handle` convention, so you never need
to know that convention exists.

- **No match** lists every currently-live session so you can see what's actually
  there.
- **Ambiguous match** (two live windows both plausibly named by your handle) lists the
  candidates and asks for something more specific; it never guesses.
- **Dead daemon** names `osiris-manager` as the thing to check
  (`systemctl --user status osiris-manager`).

Ctrl-C, or the remote process exiting, both end the session cleanly. The raw PTY
stream, not this CLI, owns your terminal for the duration, the same as any other
interactive attach.

## `osiris smoke [--chaos] [--reboot] [--json]`

The deploy-time liveness probe used by the deploy process: two independent probes,
neither silencing the other. Every named chrome route (`/` and the console page `/ui/`)
is walked directly over HTTP, and a real round-trip is made through
`osiris-mcp`'s own `smoke` tool, proving the connection pool a live agent actually gets
rather than a throwaway one spun up just to answer this call (a real bug once shipped
past more than 1600 green unit tests this way). Silent except for one line when
everything is green; on any regression, it prints the failing surfaces by name.

Run this any time you want to know whether the system is actually up, and always
right after a restart: static checks (ruff, mypy, pytest) can't catch an
event-loop-lifecycle bug; only a real post-boot probe can.

**`--chaos`**: a crash-replay test. Kills the mcp/worker processes hard, fires a burst
of concurrent session-end activity, restarts, then checks that the system's invariants
still hold after a real crash, not just a graceful restart.

**`--reboot`**: restarts every daemon unit in dependency order (boot-heal first) and
checks that Postgres, the MCP server, and the console all answer, and that the
worker's own heartbeat is fresh within budget. This restarts real daemons, so only run
it by hand, deliberately.

## `osiris seed [--compositions-only]`

`src/init.py`'s seeder as a first-class deploy step: adding a new default
composition, or re-rooming an existing one, is never a raw `asyncpg` heredoc against
the live database again. `--compositions-only` seeds and rooms `DEFAULT_COMPOSITIONS`
and skips the slow, one-time design-canon ingest (repo-relative doc paths that only
make sense on a fresh install); bare `osiris seed` runs the full process. Idempotent
either way: a second run never duplicates a composition or a room, it only heals
forward.

## `osiris launch <handle> [--model] [--fresh] [--verbose] [--debug]`

Gives a seat a running process. **Default mode: `claude --bg`**, the harness's own
background-session surface. Every process this creates is visible in the operator's
own `claude agents` list by construction. Identity is established on the session's
first turn (a boot prompt telling it to `mount()` then `claim_name(handle)`, the same
proven adoption path a human follows into a fresh office), since a `--bg` process has
no channel for env-var identity stamping (confirmed live: see `_spawn_claude_bg`'s own
docstring for the full explanation).

**`--debug` keeps the original PTY-broker mode alive** as an explicit fallback: the
manager daemon's `pty_spawn` operation, called directly, attachable via `osiris attach
<handle>`, for an incident, or when `claude --bg` isn't available. It is no longer the
default; the harness-native mode's own process is not attachable this way (it has no
PTY osiris ever opened), so reach for `--debug` specifically when you need an
interactive terminal on the fresh process.

Both modes call `trigger.py`'s `launch_seat()` directly, with `operator_authorized=True`:
that function's own docstring is explicit that no MCP-invoked caller can ever set this
flag, since it's a seat-to-seat function normally gated by a `managed_by` graph edge, but
a human driving this CLI already acts as an out-of-band authority, the same trust
boundary `src.manager.attach` already stands in for. One implementation, two entry
points, never two separately drifting copies of the spawn logic ("UNIFY LAUNCH": the
harness-native mode first, then the PTY mode). The seat-lookup guard (unknown handle,
ambiguous handle, no `anchor_cwd`) and the bounded post-spawn confirmation poll both stay
CLI-side on purpose in either mode, see `_cmd_launch_harness`'s and `_cmd_launch_pty`'s
own docstrings for why.

Both modes share the same model precedence (`--model` flag, then the target seat's own
stamped `intended_model`, then an economy default for a low-stakes wake) and the same
bounded-poll honesty discipline, never a bare `launched: true`:

- **`--debug` (PTY) mode**: polls for a few seconds (bounded, never an indefinite
  wait) for two facts: whether the window is actually alive, and whether a fresh
  process has mounted at the office and self-reported which model it's running. If
  those two disagree, the receipt reports a mismatch and names both models, a known
  bug class now caught mechanically instead of requiring a human to re-derive it from
  `whois()`/`dossier()` by hand.
- **Default (`--bg`) mode**: polls `claude agents --json` (bounded, same discipline)
  for the spawned process to appear, then reports it confirmed, with a pointer to find
  it in `claude agents` under the reported handle, plus the harness's own session id
  when the roster carries one.

**What it prints.** At most three short lines: what happened and, only if needed, one
next step as a command to copy. A seat that is not trusted by Claude Code yet gets one
line: `<dir> is not trusted by Claude Code yet: run  cd ~/<dir> && claude  , accept, then
launch again.` Granting trust stays the operator's act; osiris never writes it. The model,
session ids, why a step was skipped, and any old-transcript note are behind `--verbose`.

**A seat with an earlier session is continued, not shadowed.** When the seat has a
session `osiris resume` could continue (same candidate walk and identity gate), launch
continues it (`claude --bg --resume`, verified live on Claude Code 2.1.316) and says so
in one line. `--fresh` starts a new session on purpose. `osiris resume` speaks in the
same voice: one line on success, one line and one next step on a refusal (nothing to
resume, a session it cannot confirm is the seat's own, another account's history,
Claude Code refusing to start it), the gate's numbers behind `--verbose`.

If a live process already holds the handle, `launch` returns that instead of starting
a second one: it never launches a second process onto a seat that's already occupied.
In the default mode that process is reachable via `claude agents`/`claude resume`,
never `osiris attach` (that's for the `--debug` PTY mode only).

## `osiris proposals [accept|reject|reopen] [id ...|all]`

Judge the miner's pending proposals in one pass. Bare, it lists them, soonest to lapse
first, one short line each under a **stable id** (the first hex digits of the proposal's
own id, at least five, longer only if two pending ones would collide): what is being
filed, where the miner would file it, and the signal. Then `osiris proposals accept 8b75b
3c2d1`, `reject 3c2d1` (add `--reason '...'`; the miner reads it back), or `accept all`.
An id never changes when other proposals are judged, so a command can only land on the
proposal it names; a bare number, an id that matches nothing, or one that matches several
acts on nothing. (The first version numbered the rows 1..n, and accepting one renumbered
the rest: a second command meant for one proposal rejected another.)

`osiris proposals reopen <id> --reason '...'` puts a REJECTED proposal back to proposed
when the operator confirms the rejection was a mistake. Same supersession path as the
rejection (both stay in the history); the rejection's reason is marked withdrawn, and the
miner's budget stops counting it (the throttle counts by current status). Operator only,
or an actor that names the authorizing decision with `--ruling`; refused on an accepted
proposal (it already minted a link: retire the link), on one still proposed, and on an
expired one.

Every decision goes through the existing `proposal` accept/reject action, so the audit
trail and the refusals are unchanged. The console's Settings, Operator Desk shows the
same list with Accept, Reject and Accept all buttons (acting on the proposal's own ref),
and an Undo beside each rejection made on that page. `--verbose` adds the type, miner,
lapse date and ref; `--json` prints the list for a script.

## `osiris fleet [--full]`

The same `fleet()` MCP tool answers, called over the wire (a small MCP client, not a
second implementation of the underlying query): the roster grouped by project, live
agents expanded, retired sessions collapsed to a count. `--full` expands everything;
the bare form is the glanceable tree. Reach for this the same moment you'd otherwise
open the console's `/fleet` page from a terminal that has no browser.

## `osiris view-fold [--execute]`

The rule the operator approved on 2026-12-24 for the agent records that "look like another view
of the same session". A record is folded only if ALL FIVE facts hold, each checked fresh: no
transcript for its session, no job state file, no mail sent or received, no seat ever held, and no
links beyond its birth bookkeeping (the project it works in, who it acts for, who it succeeded).
It goes through the existing merge path, so every fold is its own event with its reason, and
`osiris merge`'s undo (`unmerge`, which for a fold that cites the operator needs the operator's
word in its reason) puts it back. A person is never touched: only agents. A record failing any one
fact is refused and left to a person. The default is a dry run that prints the list and the
refusals; `--execute` folds.

## `osiris export-records PATH` and `osiris import-records PATH`

The open format: decisions, promises and evidence as one plain text file (one JSON record per
line, versioned, every line and the whole file checksummed), history included, so a person can
read it and another tool can write it. Export first scans every text for keys, emails, home paths
and names of people, and refuses (writing nothing) until you choose per kind with
`--privacy KIND=keep|redact|drop`. Vault, seat tokens, soul content and mail are never included.
Import checks the whole file first (damaged, cut or newer-version files are refused with a plain
message), writes through the same write path as everything else, is safe to run twice, and never
merges people.

### The file, line by line (version 1)

A file is UTF-8 text, one JSON object per line, no blank lines that matter. Every object has `t`
(its kind) and `h` (its checksum). Order: one `header`, then `object`, `assertion` and `link`
lines, then one `end`. Nothing may follow `end`.

How to write and check a line, for anyone without Osiris:
- Serialise the object WITHOUT its `h` as JSON with keys sorted, no spaces after `,` or `:`, and
  non-ASCII characters written as they are (not `\uXXXX`). `h` is the lowercase hex SHA-256 of
  those UTF-8 bytes. Numbers are written the shortest way that reads back the same (`0.9`, `1`,
  `1e-07`); a value that cannot be read back identically must not be in the file.
- `header`: `format` is `osiris-open-format`, `version` is `1` (a reader that sees a larger number
  must refuse), `exported_at`, `types` (the object types asked for), `flags_chosen` (what the
  writer was told to do about each kind of private text it found: keep, redact or drop), `note`.
- `end`: `count_before` is how many lines precede it (the header included); `sha256` is the
  SHA-256 of the `h` values of those lines, as the hex text, joined in order with nothing between;
  the rest (`found`, `dropped`, `withheld`, `unlisted`, `left_out_not_active`, `scan_blind`) says
  what the writer left out and what its privacy scan could not see.
- `object`: `id` (a UUID), `native_type` (Decision, Thread, Reference, Commit, SoftwareProject,
  Agent and so on), `record` (the plain kind: `decision`, `promise`, `evidence`, `project`,
  `agent`), `canonical` (its name), `created_at` (ISO 8601).
- `assertion`: one fact about one object, in the order it was learned: `object` (the id), `name`,
  `value` (any JSON), `source` (who or what wrote it), `observed_at`, `confidence` (0 to 1),
  `grade` (how it was obtained, or null), `evidence_uri`, `evidence_sha256`, `n` (its number
  within the object), `supersedes` (the `n` it replaced, or null), `current` (whether the writer
  still held it as the current value).
- `link`: `from` and `to` (object ids), `type`, `properties`, `source`, `first_seen`,
  `valid_until` (null while the link stands), `confidence`, `grade`.

How to read the facts: an object's value for a name is the assertion with the highest
`confidence`, ties broken by the later `observed_at`, then by the later line. Earlier assertions
are history, not errors; keep them. A decision's text is its `summary`; its `kind` is the value
of `kind`. A handoff is a decision whose `kind` is `handoff` or whose `is_handoff` is true. A
promise is a Thread; it is open while its `status` is `open`. Who wrote it: the `source` of the
first `summary`. A file written by an import into another graph prefixes the names `kind`,
`status`, `is_handoff` and others with `claimed_` and writes sources as
`imported(<12 hex>)/<claimed source>#<claimed grade>@<claimed confidence>`; that is the claim
being passed on, not a ruling made where the file now sits.

A reader must refuse the whole file, saying why, when any of these holds: not UTF-8 or not
JSON per line; first line is not a `header` of this format; version above 1; a line whose `h`
does not match; no `end` or lines after it; `count_before` or `sha256` wrong. A file that has
been refused has proved nothing about its content.

What to know before trusting a file:
- The checksums catch damage, a cut file and casual edits. They are not a signature: someone who
  rewrites the file can reseal it, so a file proves nothing about who wrote it.
- Because of that, import treats every claim as a claim. Each imported row is stored with the
  source `imported(<file id>)/<claimed source>#<claimed grade>@<claimed confidence>`, the grade
  `imported`, and a confidence no higher than 0.5, so nothing from a file can read as the
  operator's ruling here. Only listed record types, assertion names and link types are read;
  everything else is skipped and counted.
- A file writes only onto records that an import of the SAME file created. A record already here
  for any other reason is reported as "already here, left alone" and nothing is written to it; an
  id that matches a record of a different type or name is refused. Joining two histories is not
  this command.
- Names that steer the local graph (kind, status, owner, project, is_handoff, retracted,
  superseded_by and the like) are stored as `claimed_<name>`, so no local reader of a ruling, an
  open promise or Needs you ever sees them. Only plain text fields (summary, rationale, body,
  name and similar) keep their names.
- Imported records are labelled. Search results and recall carry `from_file` ("from a file,
  claimed by <who>", never the importer as author); orient leaves them out of recent decisions
  and every open list and adds one line, "N records imported from files; search finds them".
  One marked part of orient shows the file's newest handoff, its open promises and, under "the
  file says the person said", up to five of its rulings that it does not show as replaced. They
  carry no authority. Whatever a file supplies is shown there on one line, in quotation marks. The same words recorded here become a record of their own, and the file's
  line goes.
  `osiris import-records FILE --into PROJECT` files every imported record under that
  project (the importer files them, not the file): the name of its folder, a project that is here
  or one the file brings along. Without it each record stays in the project the file brings; when
  a project of that name was here before, its records belong to no project, and the report says
  how many and which command files them.
- Cut on purpose: the links governs, holds, managed_by, ruled_by, succeeds_seat, succeeded_from
  and acknowledges (they give authority, which is earned here, never read from a file), Seat
  records, and every Agent field except handle, name, model and patronym (an agent arrives only
  as the name of who wrote something).
- The export file and its part file are readable by the owner only (0600), the part is removed if
  the export stops or is refused, and an existing file is never overwritten without
  `--overwrite`.
- An interrupted import leaves what it had written. Run it again and it finishes the rest;
  a third run changes nothing.
- Records that are not active (merged, retired) are left out, and the end of the file says how
  many. Events are not part of version 1: the full assertion history already carries every
  change.
- The privacy scan finds shapes, not meaning, and the file says so in its closing line
  (`scan_blind`). It looks for: keys and tokens of the common kinds (including a label such as
  `password is ...` or `"api_key": "..."`), a password inside a web address, email addresses
  (also written `name [at] host`, `name at host dot org`, `%40`, or cut by a line break or an
  invisible character), phone numbers with a leading plus, card numbers, home paths, base64
  that decodes to any of these, and the names of Person records held here. It cannot see: a
  person named in an ordinary sentence who is not a Person record, street addresses, phone
  numbers without a plus, account and identity numbers, private facts in plain words, a secret
  of a shape it does not know or a long random string with no label, anything encoded another
  way (hex, compression), or a thing split across two records. Read a file before you send it
  anywhere.
- `scripts/read_open_format.py FILE` reads and checks a file with the Python standard library
  alone (it imports nothing from Osiris) and prints decisions, open promises and handoffs with
  who wrote them, plus the writer's own list of what its scan could not see.
- Memory: both directions stream line by line. The ids of exported objects are not held;
  import holds one id per imported object. Import writes in batches (500 records with their facts,
  500 links per transaction) and fires no live events, so it is not one query per row.

## `osiris migrate [--check]`

Runs migrations from the correct environment: `alembic upgrade head`, run in-process
via alembic's own command API, never a subprocess `alembic` command. That distinction
is the whole point: a bare `alembic upgrade head` typed at a shell connects to the
production-shaped `5432` default, because `alembic/env.py` reads `DATABASE_URL` and
nothing set the development fallback first in that shell, exactly the failure mode
this CLI is built to prevent. Running it in-process means `apply_dev_fallback()` (the
same call every database-backed subcommand makes) has already set
`os.environ["DATABASE_URL"]` before alembic's own env.py ever reads it: no manual
step, nothing for a human to get wrong.

`--check` reports a pending revision without applying it, useful for a human who wants
to know, or for `osiris deploy`'s own gate below, which uses the identical comparison
to decide whether to refuse or run. Bare `osiris migrate` applies: up to date prints
and exits clean; a pending revision runs `upgrade head` and reports what it applied
(`0037..0038 applied`); a failed upgrade is reported honestly and exits nonzero, never
a raw traceback.

## `osiris setup`

The first-time install as one command, for someone with a clean clone and Docker. `osiris
setup --check` only looks: it reports what is installed, which ports are free, whether an
Osiris is already here, and prints the plan (every path it would write and every download,
with rounded sizes). `osiris setup` asks for a typed `yes` (or take `--yes`) and then
starts PostgreSQL from `deploy/compose.install.yml`, makes the encryption key,
migrates and seeds, starts the memory server and console as ordinary background
processes (no systemd; no Redis and no worker unless you pass `--with-worker`: with the
queue address (REDIS_URL) empty, background jobs are off and what needs the worker answers in
one sentence; a queue address that is set but does not answer still fails as before), records a first decision and reads it back. `--offline` downloads
nothing and stops if something would have to be fetched. `--profile core` (the default for a new install) starts the memory server with a short list of tools, `--profile full` with every tool; the choice is recorded and kept on repair. `--claude`, `--crush`, `--codex` and `--opencode` register
the memory server with that tool, only when you ask: the plan shows the file and the change first, the file is replaced atomically with the rest of it kept (a link stays a link), a file that cannot be edited safely (invalid TOML, a JSON file with comments) is left untouched and the line to add is printed. For Codex, setup also prints advice, never written: `tool_output_token_limit = 40000` at the top of its config, so a long answer is not cut in the middle. A second run repairs what setup made;
an Osiris, database or tool entry it did not make is reported and left alone. `--backup` copies the database into setup's own folder (`~/.local/state/osiris/copies/`, the newest three are kept) with its size and checksum in a note beside it, and prints the command that puts it back; the encryption key is not in the copy, keep it elsewhere too. `--restore FILE` puts a copy back, all of it or none: it checks the file, copies what is there now, stops the servers, restores into a new database, checks that it is whole and migrates it to this version, and only then changes the names of the two, in one step. If anything goes wrong before that, the records stay as they were, one sentence says so and the exit code is 1. If the database stops answering during that step, it says that the outcome is not known yet and how to look, and keeps the copy it made. Only put back copies you made yourself: a file made by somebody else can run its own code with full rights over the database; records from other people come in with `import-records`. The empty tables come first, then the rows: functions, checks, defaults, computed columns, domains, casts, operators, foreign servers and columns of another type that a database of the copy's own version does not have stop the restore before a row is loaded, and triggers, rules, views, indexes and publications before the copy is used, each by name; a subscription to another database is left out and said (a file made by hand can still run commands of its own while it is read, so this does not make a stranger's copy fit to restore); if you put them there yourself, `--accept-code` goes on (`--yes` alone does not). Sessions seen shortly before the copy was made are not shown as present, and the last lines say whether the key here opens the stored session text. What was there before stays as the database `osiris_before_restore_<time>` until the next restore or an uninstall. Of the copies made before an upgrade the newest two are kept, and of those made before a restore too, apart from the three. After you pull new code, `osiris setup --yes` again copies the database first (only when it holds records and migrations are pending), stops the servers that run the old code, migrates and starts them on the new code; if a migration fails the database stays at the revision it had (an upgrade run is one transaction), the servers stay stopped and the message names the copy. `--autostart` starts the servers again by themselves after a reboot (three user services of systemd, named after the project, shown before they are written, nothing needing root; on a Mac a LaunchAgent file is written and is untried); `--no-autostart` removes them. `--uninstall` is the way out: it stops the servers, takes back exactly what setup added to Claude Code, Crush, Codex and OpenCode (byte for byte when the file is still what setup wrote), removes autostart and the containers, writes one more copy, and KEEPS your records (data volume, key, passwords, copies), saying where they are; `--check` shows the list without doing it; `--delete-data PROJECT` (the project's name typed) deletes the records too. Setup does one of these at a time: two of them in one call are refused. Without a terminal, whatever asks for a typed yes changes nothing and says to add `--yes`. `--stop` stops the servers setup started, each only if it is still the same process. Exit
code 2 means it stopped before changing anything.

## `osiris deploy`

The deploy process as one guarded command. It replaces a manual `systemctl --user
restart osiris-mcp osiris-worker osiris-console && python scripts/osiris_smoke.py`
sequence, after a near miss: a deploy was once held because a file under `src/`
carried another agent's uncommitted work-in-progress, and the three services import
straight from the working tree; only a manually run `git status`, done at exactly the
right moment, caught it before a restart would have shipped a half-written edit.

Six steps, always in this order:

1. **The dirty-tree guard.** Any tracked file under `src/` with an uncommitted change
   (staged or not, everything but a brand-new untracked file, which nothing imports
   yet) refuses the deploy outright, naming every file. It does not guess whose work
   it is, since that's a fragile heuristic that could as easily misattribute as help;
   instead it points you at checking for any broadcast naming the file before
   assuming it's abandoned. This refusal is the correct behavior, not an
   inconvenience: a deploy is always recoverable by the operator (commit or stash,
   then re-run), which is exactly why refusing rather than restarting anyway is the
   safe default here, unlike a guard on a live-serving path, where a refusal has its
   own cost.
2. **The migration gate, before anything restarts.** The database's
   `alembic_version` is compared against the latest migration's revision id on disk;
   a match prints `migrations: up to date` and proceeds. A pending revision runs it
   (the same `osiris migrate` machinery) and prints what it applied; a failed upgrade
   refuses the whole deploy outright, nothing restarts, nothing is left
   half-migrated. This closes a real near miss: a deploy once restarted `osiris-mcp`
   onto code expecting a column the database didn't have yet, and only reported the
   pending migration afterward, a window where new code ran against the old schema,
   surviving only because those particular writes happened to be fail-open. A deploy
   is now atomic from the schema's point of view: the restart simply never happens
   until the schema underneath it is current, or the deploy refuses and says why.
3. **Restart** `osiris-mcp`, `osiris-worker`, `osiris-console` (`systemctl --user
   restart`).
4. **Smoke test**, per-surface (the same probe `osiris smoke` runs).
5. **The composition count check, verified by comparison, never assumed.** The
   database's actual composition count is compared against `DEFAULT_COMPOSITIONS`'s
   own length; a shortfall prints exactly what to run (`osiris seed`) rather than
   leaving you to guess whether it happened.
6. **The deploy snapshot.** Only on a green deploy (smoke came back clean, a real
   HEAD was recorded): pins `~/.local/bin/osiris` at a worktree checked out to the
   deployed commit (`scripts/update_deploy_snapshot.sh`), separate from the main
   checkout; see
   [`DEPLOY.md`](DEPLOY.md#the-deploy-snapshot-localbinosiris-never-runs-a-gates-candidate-tree)
   for why. This step never runs on a smoke failure; the checkout keeps running
   `osiris deploy` itself either way, only the operator-facing shortcut moves.

### Two classes of deployed surface

Not every change is gated by a restart, and `osiris deploy` says so plainly rather
than implying a hold protects everything:

- **Restart-deployed**: the long-running services (`osiris-mcp`, `osiris-worker`,
  `osiris-console`) import straight from the working tree at process start. A held,
  uncommitted change here is genuinely inert until the next restart; the dirty-tree
  guard above is what makes that hold meaningful.
- **Commit-deployed**: a `Type=oneshot` systemd timer (`osiris-preflight`,
  `osiris-backup`) reads its script fresh off disk at every fire, independent of any
  long-running process. There's no restart to gate here, and no hold protects it:
  whatever's on disk (committed or not) is already effectively live at the script's
  next tick. `osiris deploy` detects a dirty file backing one of these units (derived
  from parsing `deploy/*.service`, never a hardcoded list) and names it as an
  informational note, not a refusal; refusing a restart that has no bearing on the
  surface in question would be pointless. For these, review has to happen before the
  commit, not after.

## `osiris merge <dupe> <into> --evidence <text> [--actor <who>] [--force --because <text>]`

The command-line equivalent of `orchestrator.merge.merge`, the same underlying
function the `merge` MCP tool wraps, with no softened checks. Type is read off
`dupe`'s own form (`agent:...`/`seat:...`/else defaults to `SoftwareProject`); every
refusal the original merge verbs had is reachable unchanged. This exists for a live
client whose deferred-tool index is stale after a deploy, or a worker whose sandbox
restricts it to an installed entrypoint and refuses a raw `DATABASE_URL` script. The
merge event and `same_as` link (the same receipt surfaces the MCP wrapper prints, for
SoftwareProject merges only, matching the MCP tool's own conditional) are queried and
printed here too, so both entry points onto this function return the same receipt,
never a weaker one.

`--force` overrides the liveness guard on a SoftwareProject fold only, for the one
case that guard exists to catch: folding a project a *different* lineage's live
session currently has mounted. It's never needed when folding your own project, and
requires `--because` alongside it, naming why the guard is being overridden.

**Renamed from `fold-project`.** `fold_project` was retired as an MCP tool in favor of
`merge`/`unmerge` for findability, and the CLI had kept the old name: two parts of the
same system using different words for one action. `osiris fold-project <dupe> <into>
--evidence <text>` still works, identical arguments, SoftwareProject-only: a hidden,
deprecated alias that prints a one-line pointer to `merge` on every call. It's never
advertised in the front-door listing, but it's never silently broken either.

## `osiris unmerge <dupe> --because <text> [--actor <who>] [--execute]`

The command-line equivalent of `orchestrator.merge.unmerge`, the same function the
`unmerge` MCP tool wraps. Reverses a wrongful `merge`; type is read off `dupe`'s own
form, same rule as `merge`. **Dry run is the default**, matching the MCP tool's own
convention exactly: without `--execute` this only prints the reversal plan (nothing
written); review it, then re-run with `--execute` to apply it. Built alongside
`merge`'s own CLI rename, since the two verbs are a pair on the MCP side and had no
reason to stay asymmetric here.

## `osiris rehold <seat> --agent <agent:id> --because <text> [--override-live] [--apply] [--actor <who>]`

The command-line equivalent of `orchestrator.seats.rehold_seat`, the same function the
`seat(action='rehold')` MCP tool wraps: third-party re-assignment of a seat's `holds`
link, for the case a compaction successor's own binding is grafted onto the wrong
sibling generation with no other sanctioned way to put it back. Refuses without a
stated `--because`, the same rule as every other third-party correction on this page.
Refuses onto a seat whose current holder is live and on a different lineage than
`--agent`, unless `--override-live` names that as deliberate. **Dry run is the
default**, matching the MCP tool's own convention: without `--apply` this only prints
the preview (nothing written); review it, then re-run with `--apply`.

## `osiris charter-for <seat> --repos a,b,c --because <text> [--actor <who>] [--ruling <decision id>]`

The command-line equivalent of `charter.charter_for`, with the same guard as the MCP
tool, fully enforced (the `managed_by`/operator-actor check is the whole point of this
command, never softened here). `--repos` is the whole charter, not an increment;
`--actor` must be the seat's own manager or an operator actor (defaults to `console`,
already an operator actor), or it refuses by name. `--ruling` names a standing
operator ruling's decision id instead, letting a non-manager act under that ruling's
own authority; refused unless the ruling actually names `charter_for`.

## `osiris amend-practice <ref> <amendment> [--actor <who>]`

The command-line equivalent of `capture.amend_practice`: narrows a live practice's
guidance without touching its id, its `statement` (the idempotency key), or its
witness count. Refuses on a refuted practice or a blank amendment, the same as the MCP
tool. Folded directly into `practices()`'s own live listing, not left write-only.

## `osiris annotate-thread <ref> <note> [--actor <who>]`

The command-line equivalent of `capture.annotate_thread`, the same function the
`annotate_thread` MCP tool wraps. Appends to a thread's record without closing it;
`summary`/`status` are never touched. `ref` matches a Thread's UUID, canonical name,
short-id prefix, or summary substring, regardless of the thread's own
open/resolved/deferred status.

This was a known gap before it was built: `charter-for`'s own docstring already
listed this command (alongside `amend-decision`) as sharing `fold-project`'s shape,
shipped, deployed, and invisible to a fleet client whose deferred-tool index was
frozen, but only `fold-project`/`charter-for`/`amend-practice` had a command-line
equivalent built. It calls the orchestrator function directly with an explicit
`--actor`, the same reason those three do: a real loss of provenance otherwise, not a
generic "session" bucket.

## `osiris amend-decision <ref> <addendum> [--actor <who>]`

The other half of that same pair: the command-line equivalent of
`capture.amend_decision`. Appends reasoning to a live decision as understanding
develops, without superseding it; `summary`/`rationale`/`kind` are never touched.
Refuses when `ref` resolves to a decision already superseded (amend the successor
instead, or use `record_decision(supersedes=...)` for an actual correction).

## `osiris mint-seat <handle> [--manager <seat>] [--project] [--model] [--actor] [--adopt] [--force]`

The command-line equivalent of `mintseat.mint_seat`, a different shape of gap than
the commands above: those exist because a client's tool index can go stale; this one
exists because the `mint_seat` MCP tool has no `manager` parameter at all. It infers
the manager from the calling agent's own held seat (the calling seat is always the
manager; minting into someone else's organization is deliberately a console-only
action). A raw terminal has no mounted agent identity to infer from.

**`--manager` is inferred, not required**: omit it and this command looks for the sole
existing seat in the current directory's own pinned project and uses it. Zero or
several candidate seats refuses loudly, naming what was tried and how to disambiguate,
never a silent guess. There is no `--house`/`--project` flag for the new seat's own
project here: a worker's project is never a second, independently given value, it
comes from its manager's own project by construction, so naming `--manager` explicitly
is the only way to mint into a project the current directory isn't already pinned to
(this works automatically since `--actor` already defaults to an operator actor).
`--project` still exists, but stamps a different thing: the new seat's own `.osiris`
pin (never invented if omitted; declare it later with `charter(repos=[...])` once it
actually governs one), distinct from which project the seat itself belongs to.

One call does all of it: `ensure_seat` plus the seat-directory scaffold (directory,
`.osiris` pin carrying project and model, `CLAUDE.md` and `charter.md`), an
`intended_model` stamp, and the `managed_by` edge to the manager. Idempotent: a handle
that already names a living seat is adopted (fill-missing-only), never duplicated;
`--adopt` states that intent explicitly (refuses on no match rather than silently
minting fresh), `--force` is the only way past a near-miss handle refusal. Both are
deliberate console-only options, stated explicitly in `mint_seat`'s own MCP docstring:
an agent caller can never reach them, on purpose, since an ordinary coordinator's mint
never needs to refuse-instead-of-adopt or force past a safety guard. The receipt
prints `mint_seat`'s own occupancy-aware next step: if the seat is vacant, it names
the exact `launch(target=...)` call to start it next.

This closes a real gap: before this command existed, standing up a brand-new seat
from a terminal had no path but a hand-rolled `python -c` heredoc against the live
database, exactly what this CLI is built to prevent.

## `osiris backfill <target> [--apply] [--because R] [--only-bases ID,...] [--limit N] [--newest-first]`

The command-line equivalent of one of eight repair targets (identity/provenance
backfills), calling the same `orchestrator.backfill.run_backfill` that the `backfill`
MCP tool and the UI's Repairs panel call. Dry run is the default for every target;
`--apply` writes and requires `--because`.

## `osiris composition <list|run|run-spec|save> [name] [--spec JSON] [--kind K] [--subject S] [--fields F ...] [--take N] [--depth N] [--offset N] [--actor <who>] [--json]`

Mirrors the `composition` MCP tool for `list`/`run`/`save`; `run-spec` is a CLI-only
fourth mode straight onto `compositions.run_spec` for an ephemeral, never-saved spec.
`--spec` is a JSON object, required for `save`/`run-spec`. `--kind` (`lens` or
`watch`, default `lens`), `--subject`, `--fields`, `--take`, `--depth`, and
`--offset` mirror the composition's own run-time parameters for `save`/`run`.
`--actor` is `run-spec`-only, the caller identity used for its access-control checks.

## `osiris backup-settings <get|write> [--vault-path P] [--timer UNIT=ONCALENDAR]... [--offload-add NAME --offload-kind local|restic --offload-target PATH_OR_URL --offload-schedule ONCALENDAR [--offload-mountpoint P] [--offload-disabled]] [--offload-remove NAME] [--timer-schedules JSON] [--offbox-repositories JSON] [--because R] [--ruling REF]`

Reads or writes the backup configuration: the vault path, the five backup timer
schedules, and offload targets. `write` requires `--because`.

`--vault-path` must always resolve to a location on this machine: validated as
absolute, existing, and writable, and refused outright if it doesn't resolve onto a
mount point declared as always-present in the system configuration. The vault must
survive a reboot unattended. Sitting on the same disk as the system drive only
produces a warning, never a refusal.

`offload_targets` replaces an older, deprecated field kept readable for one more
release; a read fills in `offload_targets` automatically from the old rows when the
new field was never explicitly set. Each target is `{name, kind: local|restic,
path_or_url, expected_mountpoint (local only), schedule, enabled}`, describing an
intermittent target such as a drive only present when docked, or a network drive only
reachable on the local network, not just a single address. `--timer`/`--offload-add`/
`--offload-remove` are convenient command-line-only flags: they read the current
settings first and merge in just the named unit or target, so a one-line change
doesn't require re-typing the whole field. `--timer-schedules`/`--offbox-repositories`
(raw JSON, full replace) remain for scripted bulk writes.

## `osiris backup-status [--vault P] [--backups P] [--json]`

A live health check: timer schedules and live service state, vault dump and
base-backup counts, disk headroom, prune schedule details, and plan status. Called
directly rather than through the generic composition command, since no other path
passes through its own `--vault`/`--backups` path overrides. `--vault`/`--backups`
override the production paths, for a test or a non-standard setup.

## `osiris soul-key <status|init|rotate|restore-drill|enroll-recovery|verify-recovery|recover|reseal> [flags]`

Inspect, rotate, or recover the soul-store encryption key, check that recovery works, and
drill an off-box backup's own restorability. The key itself is created by `osiris deploy`
when missing; `init` is the manual door. `status` is instant (it reads the background
encryption job's progress; `--exact` does the slow full count). Full mechanism, custody ladder, every flag, and exact
terminal output for each action: [`KEYS.md`](KEYS.md#everyday-operation).
`status`/`init`/`rotate`/`restore-drill` are also exposed over the console's own
network routes (reachable only from the local machine). `enroll-recovery`/`verify-recovery`/`recover`
stay command-line only by design: no action here is ever exposed to an automated
agent. `reseal` moves an existing key onto the machine's TPM once your user has joined
the `tss` group; the key itself does not change (the worker also does this by itself).

```
osiris soul-key init
osiris soul-key init --restart
osiris soul-key status
osiris soul-key status --exact
osiris soul-key enroll-recovery
osiris soul-key verify-recovery
osiris soul-key rotate
osiris soul-key rotate --finish
osiris soul-key recover
osiris soul-key recover --recovery-file ./soul.key.recovery.json
osiris soul-key restore-drill
osiris soul-key restore-drill --full
osiris soul-key reseal
```

## `osiris restic-key <status|init> [--path P] [--backend host-cred|host+tpm2|file] [--json]`

The offload runner's own credential command: a separate secret from the soul key,
protecting the restic repository's own encryption rather than the soul store.
`status`/`init` only; `osiris deploy` creates the password automatically when missing, and
`soul-key enroll-recovery` wraps it into the same recovery file so `soul-key recover` brings
it back. No `rotate` yet: rotating a restic password additionally needs a live pass against
the repository itself, a deliberate scope cut for now. See [`KEYS.md`](KEYS.md#the-restic-password).

```
osiris restic-key init
osiris restic-key status
```

## `osiris offload-runner <tick|drill> [--vault P] [--json]`

`drill` runs one pass of the scheduled restore test (its own timer runs it hourly; it does
nothing unless a present target is due one, and it never runs inside a `tick`). See
[`BACKUP.md`](BACKUP.md#the-scheduled-restore-test). The rest of this section describes `tick`.

Runs one pass of the opportunistic offload runner over every enabled offload target:
an absent `local` target (for example, an unplugged drive) is skipped silently, while
a present `local` target or any `restic` target gets a real backup attempt
(initializing the repository first if it looks uninitialized). Writes a per-target
result (`last_successful_offload`/`last_attempt_at`/`last_error`) that `osiris
backup-status` reads back. Meant to run automatically every 15 minutes, but safe to
run by hand any time. Refuses with one clear error, doing nothing per-target, if
the backup password does not exist (a deploy creates it). See
[`BACKUP.md`](BACKUP.md#the-opportunistic-offload-runner).

## `scripts/osiris_prune_ladder.py [--manifest | --apply-if-clear | --apply]`: the retention schedule

Not an `osiris` subcommand yet: a standalone script, run by hand or by a weekly pair
of scheduled tasks. Thins the database dump population in `backups/` and the vault,
plus the vault's own base backups, write-ahead log archive, and transcript chains,
using a classic thinning pattern: every survivor inside 48 hours stays whole, 48 hours
to 30 days thins to one per day, 30 days to a year thins to one per week, and beyond
that thins to one per month. A dry run is always the default: a bare invocation only
prints what would be removed, `--apply` actually deletes what it just printed, and the
weekly pair instead uses `--manifest` (sends the identical dry run for review) then,
about 20 hours later, `--apply-if-clear` (applies only if that plan is still marked
current, meaning it was given in advance and not since marked stale). This is a
distinct mechanism from `osiris retention` (which thins database tables and has its
own independent `--execute` gate); this script only ever touches files on disk.

**Dormant seat transcripts.** A re-minted worker seat can carry a large resumable
transcript sitting under its own identity directory that nothing revisits once the
seat's successor takes over. `--manifest`/`--apply-if-clear` group the same
transcript-cache-prune population (dead: no file activity past `--dead-after-days`,
default 30, and fully captured by the soul store, the identical safety test every
other session-cache prune already uses) by which seat's own identity directory
produced it, naming each dormant seat and its total size in the mailed plan, for
example `worker-name: 3 file(s), 57.2 MB`. This is a summary for review, never a
separate deletion path: the underlying files apply, or don't, exactly as the flat
transcript-cache-prune population already did, behind the identical plan-then-mark-
stale gate, never outside it. `--seat-root`/`--projects-root` override the default
seat and transcript directory locations, test-only flags never set in production.

## `osiris digest [--hours N] [--mark-seen] [--json] [--text]`

The command-line equivalent of `fleet_digest`: the operator's view into the autonomous
fleet (roster/health, activity, the danger map, laundering, spend,
obligation_pressure). Omitting `--hours` matches watermark mode: what's new since the
operator last looked, never advancing the watermark unless `--mark-seen` says so
explicitly. `--text` prints the raw human-readable render with no `--json`, for a
script or a hook.

## `osiris settle [--decisions JSON] [--threads-open JSON] [--threads-resolve JSON] [--repo-path P] [--standing-orders unchanged] [--because R] [--json] [--text]`

The command-line equivalent of the `settle` MCP tool, called over the wire: the
end-of-context checkpoint. No args means the read-only completeness-check surface.
Each of `--decisions`/`--threads-open`/`--threads-resolve` is a JSON array of that
verb's own keyword arguments (`[{"summary": "...", "is_handoff": true}]` records a
handoff decision, for instance), the same convention as `osiris composition run-spec`'s
own `--spec`. Built so `scripts/osiris_hook.py`'s PreCompact fallback has a real
subcommand to record a machine-generated handoff decision through.

## Why this CLI exists

`osiris` is one of exactly two ways into this system, the other is the MCP tool
surface an agent uses. Both exist so that "how do I do X" always has a documented,
honest, idempotent answer instead of a hand-rolled one-off. If you find yourself
reaching for a raw `psql` session, a bare `systemctl` invocation, or a `python -c`
heredoc against the live database, stop: that's a gap in this surface, not a reason to
route around it. See [`../ARCHITECTURE.md`](../ARCHITECTURE.md) for how the graph
itself is structured, and report any gap you find.
