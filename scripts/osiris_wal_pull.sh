#!/usr/bin/env bash
# THE WAL PULL (vault lane item 3), its own job on its own timer (osiris-wal-pull.timer, every
# 15 minutes). It used to be the tail of osiris_backup.sh, which also takes a full pg_dump of a
# database of tens of gigabytes: the dump saturated the disk and the pull, which is small and
# should run often, waited behind it.
#
# osiris_archive_wal.sh (bind-mounted read-only from the repo into the database container) stages
# each completed WAL segment inside the pgdata volume. The container carries no bind mount for the
# vault (`docker inspect osiris-pg` shows exactly one mount, the pgdata volume), so getting
# segments OUT is the host's job: copy whatever is staged into the vault, then remove the
# in-container staging copy once it is safely out, bounding pgdata volume growth while the vault
# becomes the durable, off-container copy. A silent no-op (never a hard failure) when archiving is
# not enabled yet or the container is not reachable: WAL archiving is opt-in infrastructure.
set -euo pipefail
VAULT="${OSIRIS_VAULT:-$HOME/osiris-vault}"
# the database container: `osiris-pg` on this computer; a team install names its own (set by it)
PG_CONTAINER="${OSIRIS_PG_CONTAINER:-osiris-pg}"
mkdir -p "$VAULT"
WAL_VAULT="$VAULT/wal_archive"
mkdir -p "$WAL_VAULT"
# WHOLE AND ON THE DISK BEFORE THE ORIGINAL GOES. A copy that is only renamed into place can come
# back EMPTY after a power cut: on 2026-12-23 three segments were pulled at 03:00:01, their
# originals deleted, and the machine went down at 03:00:30; the vault kept three files of 0 bytes
# and no restore could pass them. So a copy is read back, synced (the file, then the folder that
# names it), and only then is the original removed. A bad copy already in the vault is replaced
# while the original is still there. Whatever fails leaves the original for the next run.
# Whole means: as many bytes as the original, and a compressed one also passes its own check.
good_copy() {
  [ -s "$1" ] && [ "$(stat -c%s "$1")" = "$2" ] || return 1
  case "$1" in
    *.zst|*.zst.tmp) ! command -v zstd >/dev/null 2>&1 || zstd -dcq < "$1" >/dev/null 2>&1 ;;
  esac
}
if docker exec "$PG_CONTAINER" test -d /var/lib/postgresql/data/wal_archive 2>/dev/null; then
  pulled=()
  while IFS= read -r seg; do
    [ -n "$seg" ] || continue
    # a copy the archive step is still writing: never pull or remove half a segment
    case "$seg" in *.tmp) continue ;; esac
    size="$(docker exec "$PG_CONTAINER" stat -c%s "/var/lib/postgresql/data/wal_archive/$seg" 2>/dev/null)" \
      || continue
    if ! good_copy "$WAL_VAULT/$seg" "$size"; then
      if docker exec "$PG_CONTAINER" cat "/var/lib/postgresql/data/wal_archive/$seg" \
          > "$WAL_VAULT/$seg.tmp" 2>/dev/null && good_copy "$WAL_VAULT/$seg.tmp" "$size"; then
        mv -f "$WAL_VAULT/$seg.tmp" "$WAL_VAULT/$seg"
      else
        rm -f "$WAL_VAULT/$seg.tmp"
        echo "osiris_wal_pull: $seg did not arrive whole, left in the container" >&2
        continue
      fi
    fi
    pulled+=("$seg")
  done < <(docker exec "$PG_CONTAINER" ls -1 /var/lib/postgresql/data/wal_archive 2>/dev/null)
  if [ "${#pulled[@]}" -gt 0 ]; then
    if sync "${pulled[@]/#/$WAL_VAULT/}" "$WAL_VAULT"; then
      docker exec "$PG_CONTAINER" rm -f "${pulled[@]/#//var/lib/postgresql/data/wal_archive/}" \
        2>/dev/null || true
    else
      echo "osiris_wal_pull: the copies could not be written to the disk, nothing removed" >&2
    fi
  fi
fi
