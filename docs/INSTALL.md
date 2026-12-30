<!-- topic: getting-started -->

# Installation & Setup

From a fresh clone to a running Osiris that your agent tool talks to.

---

## Fastest: one command

This works on Linux with Docker running and `uv` installed. On a Mac, or without Docker, it stops
with one line and changes nothing: use the steps below instead.

```bash
git clone https://github.com/asuramaya/osiris.git
cd osiris
./osiris setup --check   # prints the plan and the downloads, does none of it
./osiris setup           # shows the plan, asks for a typed yes, then does it
```

It starts the database, makes the encryption key, prepares the tables, starts the memory server
and the console, and records a first decision. It leaves alone any Osiris, database or tool entry
it did not make. If a run stops half way, run it again.

Register the memory server with your tool by adding `--claude`, `--codex`, `--opencode` or
`--crush`.

| Command | What it does |
|---|---|
| `./osiris setup --yes` | starts what stopped, repairs, and after you pull new code copies the database, migrates and restarts |
| `./osiris setup --stop` | stops the servers it started; the database keeps running |
| `./osiris setup --autostart` | starts the servers by themselves after a reboot (undo: `--no-autostart`) |
| `./osiris setup --with-worker` | also starts Redis and the background worker |
| `./osiris setup --profile full` | at the first install only: offers every tool instead of the short list |
| `./osiris setup --offline` | downloads nothing, and stops if something is missing |
| `./osiris setup --backup` | copies your records into setup's own folder, the newest three are kept |
| `./osiris setup --backup-status` | says whether a copy exists and how old it is |
| `./osiris setup --restore FILE` | puts a copy back, all of it or none; what was there stays beside it until the next restore |
| `./osiris setup --uninstall` | the way out; your records are kept (`--check` shows the list first) |

Good to know:

- The first `./osiris` command, `--check` too, lets `uv` install the Python packages into the clone.
- Without `--autostart` nothing starts by itself after a reboot. Run `./osiris setup --yes`.
- The worker reads finished sessions and does housekeeping. A small install runs without it.
- Keep a copy of `~/.config/osiris/soul.key` somewhere else. The backup does not hold it, and
  stored session transcripts cannot be read without it.
- Restore only copies you made yourself. A copy made by somebody else can run its own code.
- For Codex, OpenCode and Crush, setup keeps a private copy of the settings file it changed in
  `~/.local/state/osiris/originals/`, so that uninstall can put it back. Such a file can hold model
  keys. Uninstall removes the copy. Claude Code's settings file is not copied.

The rest of this page does the same by hand.

---

## 1. Prerequisites

- **System**: Linux or macOS
- **Python**: 3.12 (not 3.13), which [`uv`](https://docs.astral.sh/uv/) fetches for you
- **Database**: PostgreSQL 16 with `pg_trgm`
- **Queue**: Redis 7, needed by the background worker
- **An agent tool**: Claude Code, Codex, OpenCode, Crush, Cursor, the DeepSeek harness, or any
  other MCP client

What the test suite needs is in [`CONTRIBUTING.md`](../CONTRIBUTING.md).

---

## 2. Clone & Sync Dependencies

```bash
git clone https://github.com/asuramaya/osiris.git
cd osiris
uv sync --group full
```

---

## 3. Database & Redis Setup

### Option A: Docker

`./osiris setup` does all of this for you, with its own random passwords. By hand, make the
passwords once (files only you can read), then start the containers that read them:

```bash
export OSIRIS_SECRETS_DIR="$HOME/.local/state/osiris/secrets"
(umask 077; mkdir -p "$OSIRIS_SECRETS_DIR"
 for n in postgres_password redis_password; do head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' > "$OSIRIS_SECRETS_DIR/$n"; done
 printf 'requirepass %s\nappendonly yes\nsave 60 1\n' "$(cat "$OSIRIS_SECRETS_DIR/redis_password")" > "$OSIRIS_SECRETS_DIR/redis.conf")

# PostgreSQL 16 and Redis 7, own volumes, reachable from this computer only
docker compose -f deploy/compose.install.secure.yml up -d

export DATABASE_URL="postgresql://osiris:$(cat "$OSIRIS_SECRETS_DIR/postgres_password")@127.0.0.1:15432/osiris"
export REDIS_URL="redis://:$(cat "$OSIRIS_SECRETS_DIR/redis_password")@127.0.0.1:16379/0"
```

No install keeps the public password `osiris`. An older install that still has it is moved by
itself at the next `osiris deploy` (or by hand with `osiris secrets move`): it says first what it
will do, asks nothing, changes the password of the running database and not its data, and puts
everything back if a step fails. Files of other people that name the old address (another
project's `.env`, say) are not changed; the move names them. After a restore, the passwords are
made again and set on the fresh containers the same way.

Do not use the `docker-compose.yml` in the root of the repository. It is not for new installs.

### Option B: Existing PostgreSQL & Redis

```bash
export DATABASE_URL="postgresql://<user>:<password>@127.0.0.1:<port>/<dbname>"
export REDIS_URL="redis://127.0.0.1:<port>/0"
```

---

## 4. Database Migrations & Initial Seeding

Every command below reads `DATABASE_URL` and `REDIS_URL` from your shell. `uv sync --group full` does not put
`osiris` on your PATH: write `uv run osiris ...` in the clone.

```bash
uv run alembic upgrade head     # make the tables
uv run python -m src.init       # types, saved views and design references
```

---

## 5. Starting the Core Services

The memory server does not start without its encryption key, which protects stored session
transcripts. Make it once, as the user who runs the services:

```bash
uv run osiris soul-key init --backend file   # writes ~/.config/osiris/soul.key, readable by you only
```

Then start the services, each in its own terminal with the two exports from step 3:

```bash
# 1. The memory server, port 8790
OSIRIS_MCP_TRANSPORT=streamable-http uv run python -m src.mcp_server

# 2. The background worker
uv run arq src.workers.arq_worker.WorkerSettings

# 3. Optional: the console for people, port 8011
uv run uvicorn --factory src.api.app:create_app --loop asyncio --host 127.0.0.1 --port 8011
```

For another port, set `OSIRIS_MCP_PORT=<port>` for the server and in every shell where you run
`osiris`. To keep the services running with systemd, see
[`TEAM.md`](TEAM.md#systemd-service-files-production--local-daemon).

### Verifying Service Health

- **Console**: `curl -s http://127.0.0.1:8011/health` answers `{"status":"ok"}`.
- **Memory server**: `curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8790/mcp` answers
  `406`. That is right: it waits for an MCP client.
- **A first record**: write one, then find it again.

```bash
uv run osiris decide "Use plain files" --rationale "my first decision" --repo demo --actor agent:me
uv run osiris search "plain files"
```

---

## 6. Connecting Agent Harnesses

### A. Other harnesses and the team setup

`./osiris setup --codex`, `--opencode` and `--crush` register those tools. For the DeepSeek
harness, systemd, the recovery key and backup targets see [`TEAM.md`](TEAM.md).

### B. Claude Code

```bash
claude mcp add --scope user --transport http osiris http://127.0.0.1:8790/mcp \
  --header 'X-Osiris-Job: ${CLAUDE_JOB_DIR}'
```

Or for one project only, in its `.mcp.json`:

```json
{
  "mcpServers": {
    "osiris": {
      "type": "http",
      "url": "http://127.0.0.1:8790/mcp",
      "headers": {
        "X-Osiris-Job": "${CLAUDE_JOB_DIR}"
      }
    }
  }
}
```

### C. Cursor & Windsurf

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

## 7. Uninstall (your data stays)

If `./osiris setup` made the install, use `./osiris setup --uninstall`. It keeps your records and
says where they are.

By hand:

```bash
# 1. Stop the services: end the terminals, or with systemd:
systemctl --user disable --now osiris-mcp.socket osiris-console.socket osiris-mcp osiris-worker \
  osiris-pulse osiris-console osiris-manager osiris-boot-heal
systemctl --user list-unit-files 'osiris-*.timer'   # disable each timer listed here too
rm ~/.config/systemd/user/osiris-*
systemctl --user daemon-reload

# 2. Remove the connection from your agent tool
claude mcp remove osiris --scope user

# 3. Stop the containers without removing them: your records are in the database volume
docker compose -f deploy/compose.install.yml stop
```

Then delete the clone. Osiris also keeps files in `~/.config/osiris/` (the encryption key),
`~/.osiris/` and `~/.local/state/osiris/`. After `osiris deploy` there are also
`~/.local/share/osiris/` and the link `~/.local/bin/osiris`.

Starting the same containers again brings every record back. **Keep `~/.config/osiris/soul.key`**:
without it the stored session transcripts cannot be read.

To delete the records too, run `docker compose -f deploy/compose.install.yml down -v` before you
delete the clone, and then delete `~/.config/osiris/`.
