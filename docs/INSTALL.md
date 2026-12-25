<!-- topic: getting-started -->

# Installation & Setup

This guide takes you from an empty environment to a running Osiris instance with active agent connections across DeepSeek Harness, Claude Code, and other MCP-enabled environments.

---

## Fastest: one command

On Linux, with Docker running and `uv` installed, from the clone (on a Mac, or without
Docker, `osiris setup` stops with one line and changes nothing: follow the sections below):

```bash
uv run osiris setup --check   # looks only, changes nothing, prints the plan and downloads
uv run osiris setup           # asks for a typed yes, then does the plan
```

It starts the database (`deploy/compose.install.yml`), makes the key, migrates, starts the
memory server and the console, and records a first decision. A small install has no Redis and no
worker: nothing a newcomer does goes through them (the worker mines finished sessions and does
housekeeping, see docs/CLI.md). `--with-worker` also starts Redis and the worker. Run it again to
repair. Add `--claude`, `--crush`, `--codex` or `--opencode` to register the memory server with that tool, and
`--offline` to download nothing. It leaves an Osiris, database or tool entry it did not make
alone. A run that stops half way is picked up by running it again. After a restart of the
computer nothing starts by itself: run `uv run osiris setup --yes` again, which only starts
what stopped. `uv run osiris setup --stop` stops the servers it started. After you pull new code, run `uv run osiris setup --yes` again: it copies the database first, migrates and restarts the servers on the new code. `uv run osiris setup --backup` keeps a copy of your records and says how to put it back (keep `~/.config/osiris/soul.key` somewhere else too, the copy does not hold it). `uv run osiris setup --autostart` makes the servers start again by themselves after a reboot (undo: `--no-autostart`). The way out is `uv run osiris setup --uninstall` (add `--check` to only see the list): it keeps your records and says where they are. If you register Codex, OpenCode or Crush, setup keeps a private copy (readable only by you) of the settings file it changed in `~/.local/state/osiris/originals/`, so the uninstall can put the file back exactly; those files can hold model keys, so know that the copy exists. `--uninstall` removes it. Claude Code's settings file is never copied (it holds sign-in data): its entry is taken back through `claude mcp remove`. The sections below
do the same by hand.

---

## 1. Prerequisites

- **OS**: Linux or macOS
- **Python**: 3.12+ (managed with [`uv`](https://docs.astral.sh/uv/))
- **Database**: PostgreSQL 16+ (with `pg_trgm` and optional `pgvector`)
- **Cache/Queue**: Redis 7+
- **Agent Harnesses** (one or more):
  - [DeepSeek Harness (DSH)](https://github.com/deepseek-ai)
  - Claude Code
  - Cursor, Windsurf, OpenDevin, or any standard MCP client
- **Test-suite only** (not needed to run the service, only for `uv run pytest`):
  - Node.js: `test_js_syntax.py` shells out to `node --check` on the static UI's `.js` files
  - `zstd`: `test_dsh_adapter.py` builds its fixtures via a real `zstd`-compressed session

---

## 2. Clone & Sync Dependencies

```bash
git clone https://github.com/asuramaya/osiris.git
cd osiris
uv sync
```

---

## 3. Database & Redis Setup

### Option A: Docker (Fastest)

```bash
# Start PostgreSQL 16 and Redis 7 (stock images, own volumes, ports 15432 and 16379)
docker compose -f deploy/compose.install.yml up -d

export DATABASE_URL="postgresql://osiris:osiris@127.0.0.1:15432/osiris"
export REDIS_URL="redis://127.0.0.1:16379/0"
```

`docker-compose.yml` in the repo root is the operator's own box and not for new installs.

### Option B: Existing PostgreSQL & Redis
Export your connection strings:

```bash
export DATABASE_URL="postgresql://<user>:<password>@127.0.0.1:<port>/<dbname>"
export REDIS_URL="redis://127.0.0.1:<port>/0"
```

---

## 4. Database Migrations & Initial Seeding

Every command below reads `DATABASE_URL` (and `REDIS_URL`) from your shell. The `osiris`
command is not on your PATH after `uv sync`: run it as `uv run osiris ...` from the clone,
or activate the environment with `source .venv/bin/activate`. If you start the memory
server on a port other than 8790, export `OSIRIS_MCP_PORT=<port>` in the same shell before
you run any `osiris` command, or the command talks to port 8790.

Run database schema migrations and seed default ontology catalog types and design canon:

```bash
# Apply all Alembic migrations
uv run alembic upgrade head

# Seed catalog types, default rooms, compositions, and design references
uv run python -m src.init
```

---

## 5. Starting the Core Services

The memory server refuses to start without its encryption key (it protects stored session
transcripts). With systemd, `osiris deploy` (step 7) creates it. Running by hand, create it
once first, as the user that runs the services:

```bash
uv run osiris soul-key init --backend file   # writes ~/.config/osiris/soul.key, mode 600
```

Run these services directly or manage them via systemd (see [Step 7](#7-systemd-service-management)):

```bash
# 1. Start the persistent FastMCP server (default port 8790)
OSIRIS_MCP_TRANSPORT=streamable-http uv run python -m src.mcp_server

# 2. Start the background worker (queue drain, lease cleanup, and digests)
uv run arq src.workers.arq_worker.WorkerSettings

# 3. (Optional) Start the human-facing FastAPI console (default port 8011)
uv run uvicorn --factory src.api.app:create_app --host 127.0.0.1 --port 8011
```

### Verifying Service Health
- **First record**: `uv run osiris decide "Use plain files" --rationale "my first decision" --repo demo --actor agent:me`, then `uv run osiris search "plain files"` finds it again.
- **Console**: `curl -s http://127.0.0.1:8011/health` → `{"status":"ok"}`
- **MCP Server**: `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8790/mcp` → `406` (406 indicates the streamable HTTP endpoint is active and awaiting client handshake).

---

## 6. Connecting Agent Harnesses

### A. DeepSeek Harness (DSH)

#### 1. Add MCP Server Bridge
In your DSH profile configuration (e.g. `~/.dsh/profiles/web/cordis.patch.yml`):

```yaml
plugins:
  "@deepseek-ai/dsh-mcp-client":
    servers:
      osiris:
        type: streamable-http
        url: http://127.0.0.1:8790/mcp
```

#### 2. (Optional) Install the Native DSH Cordis Plugin
To enable in-process auto-mounting and automatic context-seam settlement, install the
plugin into your own DSH checkout (the plugin source lives in this repo, under
`dsh-plugin/osiris-bridge/`, and is copied into the harness, never authored there):

```bash
dsh-plugin/install.sh [/path/to/deepseek-harness] [/path/to/dsh/profile]
```

Both arguments are optional; each defaults to the paths named in the script itself.
Safe, and required, to re-run after every upstream harness pull. See
`dsh-plugin/README.md` for what the script does and why.

---

### B. Claude Code

Add Osiris to your Claude Code user config:

```bash
claude mcp add --scope user --transport http osiris http://127.0.0.1:8790/mcp \
  --header 'X-Osiris-Job: ${CLAUDE_JOB_DIR}'
```

`osiris deploy` then approves the server once for every directory (it adds `osiris` to
`enabledMcpjsonServers` in `~/.claude/settings.json`, keeping every other setting), so Claude
Code stops asking you to approve it again for each new git worktree or repo. Re-running is a
no-op, and a settings file it cannot safely merge is left untouched and reported.
`python -m src.orchestrator.onboard` writes no per-repo `.mcp.json` once the user-scope registration above exists
(pass `--repo-pinned` to write one anyway).

Or add to project-specific `.mcp.json` (without the user-scope registration above):

```json
{
  "mcpServers": {
    "osiris": {
      "type": "streamable-http",
      "url": "http://127.0.0.1:8790/mcp",
      "headers": {
        "X-Osiris-Job": "${CLAUDE_JOB_DIR}"
      }
    }
  }
}
```

---

### C. Cursor & Windsurf

In Cursor/Windsurf MCP configuration:

```json
{
  "mcpServers": {
    "osiris": {
      "url": "http://127.0.0.1:8790/mcp"
    }
  }
}
```

---

## 7. Systemd Service Management (Production / Local Daemon)

To keep Osiris running persistently in the background across reboots:

```bash
mkdir -p ~/.config/systemd/user
cp deploy/user/*.service ~/.config/systemd/user/

# Reload and enable units
systemctl --user daemon-reload
systemctl --user enable --now osiris-mcp osiris-worker osiris-pulse osiris-console osiris-manager

# Allow user units to persist after logout
loginctl enable-linger "$USER"
```

Check status:
```bash
systemctl --user status osiris-mcp osiris-worker osiris-manager
```

---

## 8. Recovery method and backup targets (first run only)

The encryption key and the backup password need no command: `osiris deploy` (step 7) creates
both when they are missing, before it restarts the services, and a background job in the
worker encrypts any older plain-text rows and shows its progress in `osiris soul-key
status`. Only the steps that need you are left. Run each in your own terminal, as the same
user the services run as (your own login user, for the deployment shape used above):

```bash
# 1. Enroll a FIDO2 Security Key as your recovery path (plug it in first). The same
#    enrollment also protects the backup password
osiris soul-key enroll-recovery

# 2. Optional: prove the recovery works. Same PIN and touch, changes nothing
osiris soul-key verify-recovery

# 3. Add your offload targets: a local drive, a network drive, or both (see BACKUP.md)
osiris backup-settings write \
  --offload-add nas --offload-kind restic --offload-target "sftp:nas.local:/backups/osiris" \
  --offload-schedule "*:0/15" --because "first-run offload target"

# 4. Run one offload attempt by hand to confirm it actually reaches the target
osiris offload-runner tick

# 5. Prove the offload target genuinely restores, not just that it accepted a backup
osiris soul-key restore-drill
```

`osiris backup-status` and the console's Settings pane, opened from the command palette or
the header's gear icon, are your ongoing dashboard after this. See
[`BACKUP.md`](BACKUP.md) and [`REFERENCE.md`](REFERENCE.md#the-consoles-settings-pane).

---

## 9. Uninstall (your data stays)

Osiris puts files in these places only: the clone, the two containers (or your own
database and Redis), `~/.config/osiris/` (the encryption key), two small folders
`~/.osiris/` and `~/.local/state/osiris/`, your agent tool's own settings (the connection),
and, if you used systemd, the unit files. Take the program away and keep what you wrote:

```bash
# 1. Stop what you started. If `osiris setup` started them:  uv run osiris setup --stop
#    (it stops each one only if it is still the process setup started). With systemd:
systemctl --user disable --now osiris-mcp.socket osiris-mcp osiris-worker osiris-pulse osiris-console osiris-manager
rm ~/.config/systemd/user/osiris-*.service ~/.config/systemd/user/osiris-*.socket
systemctl --user daemon-reload

# 2. Forget the connection in your agent tools
claude mcp remove osiris --scope user

# 3. Stop the containers, but do not remove them: the decisions live in the database volume
docker compose -f deploy/compose.install.yml stop

# 4. Delete the clone
rm -rf ./osiris
```

Starting the same containers again brings every decision back. **Keep
`~/.config/osiris/soul.key`**: stored session transcripts are encrypted with it, and
without it they cannot be read. Only when you want everything gone: `docker compose -f
deploy/compose.install.yml down -v` deletes the data, then delete `~/.config/osiris/`.
