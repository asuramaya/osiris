<!-- topic: operations -->

# Running it for a whole team of agents

For somebody who runs Osiris as a lasting service for many agents on one computer. A first install
needs none of this: see [`INSTALL.md`](INSTALL.md).

---

## The DeepSeek harness (DSH)

#### 1. Add the memory server

In your DSH profile, for example `~/.dsh/profiles/web/cordis.patch.yml`:

```yaml
plugins:
  "@deepseek-ai/dsh-mcp-client":
    servers:
      osiris:
        type: streamable-http
        url: http://127.0.0.1:8790/mcp
```

#### 2. Optional: the DSH plugin

The plugin registers each session with Osiris by itself and saves its state before the context is
compacted. Install it into your own checkout of the harness, and run this again after every update
of the harness:

```bash
dsh-plugin/install.sh /path/to/deepseek-harness ~/.dsh/profiles/web
```

Give both paths. `dsh-plugin/README.md` says what the script changes.

---

## Systemd service files (Production / Local Daemon)

The files in `deploy/user/` are user services. They expect:

- the clone at `~/code/osiris`, with `uv sync` done,
- Postgres on `127.0.0.1:5601` and Redis on `127.0.0.1:6396`.

The install containers can listen on those ports. If they already run on other ports, this makes
them again on the new ones; the records stay in their volume.

```bash
export OSIRIS_DB_PORT=5601 OSIRIS_REDIS_PORT=6396
docker compose -f deploy/compose.install.yml up -d

export DATABASE_URL="postgresql://osiris:osiris@127.0.0.1:5601/osiris"
export REDIS_URL="redis://127.0.0.1:6396/0"
uv run alembic upgrade head
uv run python -m src.init
```

Then install the service files, make the encryption key and start the services. The memory server
and the worker do not start without the key. If there is one already, `init` refuses and changes
nothing.

```bash
mkdir -p ~/.config/systemd/user
cp deploy/user/*.service deploy/user/*.socket ~/.config/systemd/user/
systemctl --user daemon-reload
uv run osiris soul-key init
systemctl --user enable --now osiris-mcp.socket osiris-mcp osiris-worker osiris-pulse osiris-console osiris-manager

# keep them running after you log out
loginctl enable-linger "$USER"
```

Check them:

```bash
systemctl --user status osiris-mcp osiris-worker osiris-console osiris-manager
```

The timers that copy the database look for a Docker container called `osiris-pg`. The install
container has another name, so with it those copies fail: use `./osiris setup --backup` or
`deploy/backup.sh` instead, or run Postgres in a container of that name (`deploy/up.sh` shows the
settings it needs).

From then on `uv run osiris deploy` brings new code live. It also installs changed service files
and the timers. See [`DEPLOY.md`](DEPLOY.md#routine-deploys-osiris-deploy).

---

## Recovery method and backup targets (first run only)

`osiris deploy` makes the encryption key and the backup password when they are missing. These steps
need you. Run them in your own terminal, as the user who runs the services:

```bash
# 1. Let a FIDO2 security key open the encryption key if this computer is lost (plug it in first)
uv run osiris soul-key enroll-recovery

# 2. Prove that it works. PIN and touch, changes nothing
uv run osiris soul-key verify-recovery

# 3. Add a place for the backups: a local drive, a network drive, or both
uv run osiris backup-settings write \
  --offload-add nas --offload-kind restic --offload-target "sftp:backup-host:/backups/osiris" \
  --offload-schedule "*:0/15" --because "first backup target"

# 4. Send a backup there now
uv run osiris offload-runner tick

# 5. Prove that it can be restored
uv run osiris offload-runner drill
```

Afterwards `uv run osiris backup-status` and the Backups page of the console show how the backups
are doing. See [`BACKUP.md`](BACKUP.md), [`KEYS.md`](KEYS.md) and
[`REFERENCE.md`](REFERENCE.md#the-consoles-settings-pane).
