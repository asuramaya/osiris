<!-- topic: deployment -->

# Deployment

How Osiris runs as a lasting service: its processes, how new code goes live, and what to watch. This is
for the layout in [`TEAM.md`](TEAM.md): the clone at `~/code/osiris`, Postgres on port 5601 and Redis on
6396. If you installed with `./osiris setup`, update with `./osiris setup --yes` and leave
`osiris deploy` alone.
For a first install see [`INSTALL.md`](INSTALL.md), for the user services
[`TEAM.md`](TEAM.md#systemd-service-files-production--local-daemon).

The processes share only Postgres and Redis. None of them calls another to do its work, so each can
stop without taking the others down.

| Unit | Process | What it does | If it stops |
|------|---------|------|-----------|
| `osiris-mcp` | `python -m src.mcp_server` | the memory server all agents use | agents cannot read or write until it is back; its socket stays open during a restart |
| `osiris-worker` | `arq src.workers.arq_worker.WorkerSettings` | background work: the queue, watches, scheduled jobs, repair of broken runs | that work waits and goes on after a restart |
| `osiris-console` | `uvicorn --factory src.api.app:create_app` | the pages for people | the pages are away, nothing else; its socket stays open during a restart |
| `osiris-manager` | `python -m src.manager.daemon` | holds the terminals of agent sessions started through it, and lists and ends them | those sessions cannot be started or reached |
| `osiris-pulse` | `python -m src.orchestrator.pulse --watch N` | notices new commits in your repositories and reads them in; never writes to them | new commits are not noticed |
| `osiris-boot-heal` | a short script at start | puts damaged service files right before the others start | nothing, until a file is damaged |

## Routine deploys: `osiris deploy`

```bash
uv run osiris deploy
```

Run it from the checkout after you pull new code. It:

1. refuses if a tracked file under `src/` has uncommitted changes, and names the files,
2. runs waiting migrations before anything restarts, and stops if one fails,
3. makes the encryption key and the backup password if they are missing,
4. makes the program's compiled files, then installs changed service files and timers,
5. restarts the services and checks that they answer,
6. as the very last step, after smoke is green, moves an older install off the public database
   password (`osiris secrets move`; it says what it will do first, and puts everything back if it
   cannot finish; `osiris deploy --keep-passwords` leaves it for you to run when you say),
7. says what is still to be done, for example `osiris seed`.

The full process is in [`CLI.md`](CLI.md#osiris-deploy). Do not restart the services by hand to
bring new code live: that skips all of these checks.

A change under `deploy/user/` belongs in the repository, because each deploy writes these files
again. Put settings for one computer into a drop-in (`systemctl --user edit osiris-mcp`).

## The deploy snapshot: `~/.local/bin/osiris` never runs a test candidate's tree

`~/.local/bin/osiris` does not point into your checkout. It points into a second worktree,
`~/.local/share/osiris/deployed`, which holds the last commit that was deployed successfully. So
the command keeps running deployed code while the checkout holds something else, such as a branch
under test.

`scripts/update_deploy_snapshot.sh` moves the snapshot at the end of a successful deploy. A failed
deploy leaves it where it was. Run `osiris deploy` itself from the checkout.

## The discipline: nothing heavy runs in a request path

The console hands heavy work to the worker and answers at once. For example,
`POST /cases/{id}/expand` puts a job into the queue, and `GET /cases/{id}/stream` shows its progress
from the database. A job that runs away cannot block the console.

## Why the cut is safe (the reliability is in the kernel)

The worker can be stopped at any moment:

- **One claim.** A unique index lets exactly one worker claim a job.
- **A lasting outbox.** Events are written in the same transaction as the change. A restarted
  worker sends what was not sent.
- **Writing twice changes nothing.** Objects are found by their name before they are made, so a job
  that runs again does not make copies.
- **Broken runs are released.** If a worker dies in the middle of a job, `reap_stale_runs` marks
  the run failed after a time limit, and it can be claimed again. Runs that wait for a person are
  left alone.

`tests/test_failure_drill.py` proves this.

## Install (single machine)

Most installs use the user services in [`TEAM.md`](TEAM.md#systemd-service-files-production--local-daemon).
For a separate service account there are system services in `deploy/`, with the code in
`/opt/osiris` and the settings in `/etc/osiris/osiris.env`:

```bash
sudo useradd -r -s /usr/sbin/nologin osiris
sudo install -d -o osiris /opt/osiris /var/lib/osiris/artifacts /etc/osiris
sudo cp deploy/osiris.env.example /etc/osiris/osiris.env   # then edit it, and uncomment
                                                           # OSIRIS_SOUL_KEY_FILE=/etc/osiris/soul.key
# put the clone into /opt/osiris, run `uv sync --group full` there, then with DATABASE_URL set
# `uv run alembic upgrade head` and `uv run python -m src.init`

# the encryption key: the memory server and the worker do not start without it
sudo /opt/osiris/.venv/bin/osiris soul-key init --backend file --path /etc/osiris/soul.key --owner osiris

sudo cp deploy/osiris-api.service deploy/osiris-worker.service deploy/osiris-mcp.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now osiris-api osiris-worker osiris-mcp
```

Here the console is called `osiris-api`. Postgres and Redis run as their own services or
containers. `osiris deploy` serves the user services only. Here you update by hand: stop the three
services, pull, `uv sync --group full`, migrate, start them.

## Postgres tuning

`osiris-pg-autotune.timer` runs once a day and sets Postgres to suit the memory and processors of
the computer (`src/orchestrator/pg_autotune.py`). `osiris deploy` does the same. Settings that need
a restart of Postgres wait for the next one, which is yours to do.

Do not put fixed values into the container's command line: they would win over the tuned ones.
`deploy/postgres_tuning.sql` and `deploy/postgresql.conf` hold fixed example values for a database
that the timer does not reach.

## The heartbeat and user-level units (single-operator dev machine)

The service files in `deploy/user/` run as you, against the checkout in your home folder. How to
install them is in [`TEAM.md`](TEAM.md#systemd-service-files-production--local-daemon).

The pulse service cannot report its own death, so that is worked out when you look: the
`pulse-digest` view starts with a line that says how old the last beat is, and says so plainly when
the service is dead.

## Soul-store encryption

Osiris encrypts the stored session transcripts itself. By default the key is sealed as a systemd
credential of your user, never a plain file unless you ask for `--backend file`. `osiris deploy`
makes it when it is missing.

**Without a key the memory server and the worker refuse to start** and name the command that makes
one. A worker started by hand, without `OSIRIS_WORKER_ROLE=primary`, does not check.

One step needs you: let a security key open it, so that a lost computer does not mean lost
transcripts.

```bash
osiris soul-key enroll-recovery
```

[`KEYS.md`](KEYS.md) has every command, how to recover, and how to change the key.

### More than one way to open the key: the envelope

One security key can be lost. The envelope seals the same encryption key to several of them, and
any one opens it. Adding or removing one does not touch the stored transcripts, and the services
keep running. Run these in your own terminal, as the user who runs the services:

```bash
# a second security key, kept somewhere else: plug in the NEW one
osiris soul-key envelope add-key --label "spare key"

# a recovery code that needs no hardware
osiris soul-key envelope add-code --label "printed code"

# who can open it, and prove that each one really does
osiris soul-key envelope list
osiris soul-key envelope verify --recipient k2
```

- Adding either one, or removing one, first asks you to prove it is you: touch a security key that is already in the
  envelope, or, if that key is lost, type one of its recovery codes (`--proof ID`). Without that,
  nothing is added or removed. If every key and every code is lost, nothing can be added or
  removed; `osiris soul-key rotate` needs no proof. Every add and every removal is told to your desk (For you). This stops
  accidents and casual misuse; it does not stop somebody who controls your user account (see
  [KEYS.md](KEYS.md#the-recovery-envelope)).
- The code is shown once, on the screen only. Write it on paper at that moment. It is stored
  nowhere and nobody can bring it back.
- At least one security key must stay in the envelope. A code alone is not enough.
- Prove each one after you add it, and again when `osiris backup-status` calls it stale.
  `osiris soul-key envelope check` looks at the file without opening it.
- `osiris soul-key envelope remove --recipient k2` takes one out. It does not take back an old copy
  of the envelope. To make old copies useless, run `osiris soul-key rotate` and seal the envelope
  again.

`osiris at-home` lists everything that waits for you in person, with the command for each.

## Full topology as one stack (containers)

[`../deploy/docker-compose.full.yml`](../deploy/docker-compose.full.yml) runs Postgres, Redis, the
migrations, the console and the worker as containers. It does not include the memory server.

```bash
docker compose -f deploy/docker-compose.full.yml up -d --build
docker compose -f deploy/docker-compose.full.yml --profile satellite up -d   # adds a satellite
```

Without the compose plugin, `deploy/up.sh` starts the databases as containers and the console and
worker as plain processes. `deploy/down.sh` stops them and keeps the data.
`up.sh` is for the first start only: afterwards start the databases with
`docker start osiris-pg osiris-redis`, and the console and worker by hand.

## Claude Code session hooks running on a different machine

The hooks of Claude Code report to the memory server at `127.0.0.1:8790`. For a session on another
computer, set these where its hooks run:

```bash
OSIRIS_AUTOMOUNT_URL=http://<server>:8790/automount
OSIRIS_SWEEP_URL=http://<server>:8790/sweep
OSIRIS_SPAWN_URL=http://<server>:8790/spawn
OSIRIS_SESSION_END_URL=http://<server>:8790/session-end
OSIRIS_STOP_URL=http://<server>:8790/stop
OSIRIS_HEARTBEAT_URL=http://<server>:8790/heartbeat
OSIRIS_SUCCESSION_URL=http://<server>:8790/succession
```

A hook that cannot reach the server does not stop the session. It writes the address and the result
to its error output, so look there if sessions do not appear. The server listens on this computer
only by default, so the other one needs a private way to it, such as an SSH tunnel. Do not open the
port to a network.

## Operational checklist (before a watch goes live for a user)

- **Limit the alerts.** Every alert is recorded; only sending is limited, by
  `OSIRIS_ALERT_MAX_PER_WINDOW` in `OSIRIS_ALERT_WINDOW_SECS` for each watch, and once for each
  object in `OSIRIS_ALERT_COOLDOWN_SECS`.
- **Say where alerts go.** A watch with a `webhook_url` sends there. Otherwise, with
  `OSIRIS_ALERT_EMAIL` set, Osiris sends mail (`OSIRIS_SMTP_HOST`, `_PORT`, `_USER`, `_PASSWORD`).
  Otherwise the alert is only recorded and logged.
- **Watch the worker.** `GET /health/worker` on the console answers `ok`, `stale` or `never`, with
  the age of the last beat. Point an uptime check at it.
- **Back up, and try the restore.** The backup timers, the vault and off-box targets are in
  [`BACKUP.md`](BACKUP.md). The timers for database copies reach Postgres through a Docker
  container called `osiris-pg`. Without them there are two plain scripts. The restore **replaces
  everything** in the database it is given, so try it on a throwaway one:

  ```bash
  DATABASE_URL=... OSIRIS_BACKUP_DIR=/var/backups/osiris KEEP=14 deploy/backup.sh
  DATABASE_URL=...(throwaway) deploy/restore.sh /var/backups/osiris/osiris-<stamp>.dump
  ```
- **Keep test files out of `/tmp`.** It often lies in memory and has a limited number of files,
  shared by all agents. Tests write to `$TMPDIR`, or to `/var/tmp` when it is not set.
- **Leftovers are removed daily.** `osiris-cleanup.timer` deletes old test files (two days; files
  it does not know, fourteen), agent worktrees that are merged, clean and idle for three days, with
  their branches, and unused Docker images, build cache and unnamed volumes. A worktree with
  uncommitted work stays. A named volume, such as the database's, is never touched. To see what it
  would do: `uv run python scripts/osiris_cleanup.py`.
- **Forgotten duties are named.** A duty nobody touched for 7 days brings its owner one message.
  After 7 more silent days you get one. Nothing is closed by itself. Turn it off with
  `OSIRIS_OBLIGATION_HYGIENE_ENABLED=false`.

## The connection envelope at scale

Agent sessions do not open their own database connections. Their status line (`/heartbeat`) and the
end of each turn (`/stop`) go through the memory server, which has a fixed number of connections.
More sessions mean more requests, not more connections.

| Service | Connections at most | Name in `pg_stat_activity` |
|---|---|---|
| `osiris-mcp` | 8 | `osiris-mcp` |
| `osiris-worker` | 4 | `osiris-worker` |
| `osiris-console` (api) | 10 | `osiris-console` |
| `osiris-manager` | 10 | `osiris-manager` |
| **Fixed budget** | **32 / 72** | |

The sizes are `OSIRIS_MCP_POOL_SIZE`, `OSIRIS_WORKER_POOL_SIZE`, `OSIRIS_API_POOL_SIZE` and
`OSIRIS_MANAGER_POOL_SIZE`. Autotuning adds 40 to their sum, which gives `max_connections = 72`.
Postgres keeps 3 for itself. That leaves **37 connections of headroom** for commands, scripts and
ingest runs, which open their own and carry names such as `osiris-cli:<command>`.

A pool that holds all its connections open is normal. It is too small only when requests wait for
one: the logs then speak of starvation or timeouts. In that case:

1. Look for a slow request first. A connection is busy for as long as its request runs.
2. Raise the pool of the service that waits. `max_connections` follows at the next restart of
   Postgres.
3. Think of pgbouncer only when many short scripts together use up the headroom.
