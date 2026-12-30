#!/usr/bin/env bash
# Single-box bring-up of the full topology WITHOUT the docker-compose plugin (this box
# doesn't have it yet). Infra (Postgres + Redis) runs as containers; the API and worker
# run as local processes — same rings, same PG+Redis bus, fate-isolated. Once the
# compose plugin is installed, prefer:
#   docker compose -f deploy/docker-compose.full.yml up -d --build
set -euo pipefail
cd "$(dirname "$0")/.."

PG_PORT="${PG_PORT:-5432}"
REDIS_PORT="${REDIS_PORT:-6379}"

# Random passwords, made once on this computer and kept in files only you can read (the same
# files `osiris setup` and `osiris secrets move` use). They are never put in an argument of a
# command: the database reads its password from a mounted file, Redis reads a config file.
SECRETS="${OSIRIS_STATE_DIR:-$HOME/.local/state/osiris}/secrets"
(umask 077; mkdir -p "$SECRETS")
for name in postgres_password redis_password; do
  [ -s "$SECRETS/$name" ] || (umask 077; head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n' >"$SECRETS/$name")
done
[ -s "$SECRETS/redis.conf" ] || (umask 077; printf 'requirepass %s\nappendonly yes\nsave 60 1\n' \
  "$(cat "$SECRETS/redis_password")" >"$SECRETS/redis.conf")
export DATABASE_URL="postgresql://osiris:$(cat "$SECRETS/postgres_password")@127.0.0.1:${PG_PORT}/osiris"
export REDIS_URL="redis://:$(cat "$SECRETS/redis_password")@127.0.0.1:${REDIS_PORT}/0"

echo "[up] infra (Postgres + Redis) as containers"
# COMPOSE DRIFT FIX (Thoth mail 9122 item 2, wave 16): this used to run --rm with no
# volume at all — a real restart cycle would have STOPPED AND REMOVED the container,
# discarding every row silently, and never configured WAL archiving (archive_mode/
# archive_command), the exact "a recreate can never drop WAL archiving" failure this
# fix closes. Named volume osiris-pg-data (not an anonymous/compose-prefixed one) is
# THE volume the real box's own osiris-pg already runs on (confirmed via `docker
# inspect osiris-pg` and osiris_archive_wal.sh's own header comment) — using the same
# name here means a recreate on THIS box reattaches to real data instead of silently
# starting empty. --restart unless-stopped matches the live box's own policy (a crash
# self-heals; a deliberate `docker stop` stays stopped, matching deploy/down.sh).
#
# archive_mode/archive_command/wal_level are the STRUCTURAL facts nothing else
# rederives — scripts/osiris_archive_wal.sh (bind-mounted read-only from the repo, so
# it's always the checked-in version, never a stale manually-`docker cp`'d copy) is
# what archive_command actually invokes.
#
# wal_compression=lz4 and archive_timeout=300 are part of the same structural set: the first
# compresses the full-page images that make up nearly all of the WAL volume, the second
# closes and archives the current WAL segment at least every five minutes, so a restore
# can reach to within five minutes of "now" even when the database is quiet (with the
# default of 0 the newest partial segment is never archived until it fills). Both are
# reloadable settings, and on a running box they are also persisted in the data volume's
# postgresql.auto.conf, so a recreate that keeps the volume keeps them too.
#
# TUNING FLAGS (shared_buffers/effective_cache_size/work_mem/maintenance_work_mem/
# random_page_cost) ARE DELIBERATELY NOT SET HERE ANYMORE: scripts/osiris_pg_autotune.py
# (deploy/osiris-pg-autotune.timer, daily) derives these from the box's own RAM/CPU and
# persists them via ALTER SYSTEM — the values that WERE hardcoded here (4GB/12GB/32MB/
# 512MB) are years-stale relative to what's live now (measured: shared_buffers alone is
# live at 7.7GB, not 4GB) and a recreate using this script would have silently DOWN-
# TUNED a production box back to those old numbers every time. The image's own stock
# defaults are a safe day-0 floor; autotune's first daily run corrects them within 24h.
# osiris-pg is postgres:16 plus pg_repack (deploy/pg/Dockerfile); build it first.
docker build -q -t osiris-pg:16-repack deploy/pg >/dev/null
docker run -d --name osiris-pg --restart unless-stopped \
  -e POSTGRES_USER=osiris -e POSTGRES_PASSWORD_FILE=/run/secrets/postgres_password -e POSTGRES_DB=osiris \
  -v "$SECRETS/postgres_password:/run/secrets/postgres_password:ro" \
  -p "127.0.0.1:${PG_PORT}:5432" \
  -v osiris-pg-data:/var/lib/postgresql/data \
  -v "$(pwd)/scripts/osiris_archive_wal.sh:/var/lib/postgresql/data/osiris_archive_wal.sh:ro" \
  osiris-pg:16-repack \
  -c wal_level=replica -c archive_mode=on \
  -c archive_command='bash /var/lib/postgresql/data/osiris_archive_wal.sh %p %f' \
  -c wal_compression=lz4 -c archive_timeout=300 >/dev/null
docker run -d --name osiris-redis --restart unless-stopped \
  -p "127.0.0.1:${REDIS_PORT}:6379" -v osiris-redis-data:/data \
  -v "$SECRETS/redis.conf:/run/secrets/redis_conf:ro" redis:7 \
  sh -c 'cp /run/secrets/redis_conf /data/redis.conf && chmod 600 /data/redis.conf && exec docker-entrypoint.sh redis-server /data/redis.conf' >/dev/null

echo "[up] waiting for Postgres"
for _ in $(seq 1 30); do docker exec osiris-pg pg_isready -U osiris >/dev/null 2>&1 && break; sleep 0.5; done

echo "[up] migrate to head"
uv run --group full alembic upgrade head >/dev/null

echo "[up] API (uvicorn) + worker (arq) as separate processes"
uv run --group full uvicorn src.api.app:app --loop asyncio --host 127.0.0.1 --port 8011 >/tmp/osiris-api.log 2>&1 &
echo $! > /tmp/osiris-api.pid
uv run --group full arq src.workers.arq_worker.WorkerSettings >/tmp/osiris-worker.log 2>&1 &
echo $! > /tmp/osiris-worker.pid

echo "[up] done. API on http://127.0.0.1:8011  (logs: /tmp/osiris-{api,worker}.log)"
echo "[up] down with: deploy/down.sh"
