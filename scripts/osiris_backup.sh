#!/usr/bin/env bash
# The graph's backup process (born 2026-07-08, the day an anonymous-volume arrangement
# nearly lost the whole database at a reboot; residuals closed under task #51).
#
# Daily (timer, 04:30): dump the durable container's DB straight to the VAULT (the
# canonical copy: backups/ keeps only the last day, and the vault owns retention),
# refresh the repo's git bundle, and hardlink the dump into backups/ for fast local
# access to the last day only. Same-disk still (an off-box destination remains a future
# option, not yet configured).
set -euo pipefail
# Portable: derive the repo from THIS script's location, never a hardcoded home. A path baked
# to one machine is a script that only works for the person who wrote it.
REPO="${OSIRIS_REPO:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}"
DIR="$REPO/backups"
VAULT="${OSIRIS_VAULT:-$HOME/osiris-vault}"
# the database container: `osiris-pg` on this computer; a team install names its own (set by it)
PG_CONTAINER="${OSIRIS_PG_CONTAINER:-osiris-pg}"
mkdir -p "$DIR" "$VAULT"

# COMPRESSED, -Fc (the vault lane, item 1): there is no penalty on the live server for
# using compression here; it runs in the pg_dump CLIENT, the reads it issues are
# identical to a plain -Fp dump, only the dump's own wall-clock grows.
# -Fc's own custom format also restores selectively and in parallel (`pg_restore -j`),
# which a flat .sql text dump cannot. Extension is `.dump`, never `.sql`: -Fc is a binary
# format, and a `.sql`-named custom-format file misleads the next reader into `psql <`ing
# it, which fails opaquely on binary garbage instead of naming the actual mistake.
#
# THE DISK GUARD (the vault lane, item 5): refuse to WRITE a new full dump when there is
# not room for one. This is the same emergency that opened the whole lane (92% full, ~3
# days runway at 44GB/day), caught by a human noticing rather than by any check in this
# house. A refusal alarms the desk and skips ONLY this dump; it never prunes anything
# itself (that stays osiris_prune_ladder.py's job, always dry-run until a human clears
# it) and never blocks the rest of this script's other duties (bundle/local cache/WAL
# pull all still run below). Checks $VAULT now, not $DIR: the vault is where the real
# write lands (see below).
NEW_DUMP=""
if ! "$REPO/.venv/bin/python" "$REPO/scripts/osiris_disk_guard.py" "$VAULT"; then
  "$REPO/.venv/bin/python" "$REPO/scripts/osiris_alarm.py" --from backup \
    "DISK GUARD: refusing to write a new full pg_dump into $VAULT — not enough free space " \
"for another dump the size of the last one plus margin. Run scripts/osiris_prune_ladder.py " \
"for a dry-run of what could be pruned; nothing is deleted automatically." || true
elif "$REPO/.venv/bin/python" "$REPO/scripts/osiris_dump_gate.py" "$VAULT"; [ $? -eq 10 ]; then
  # ONLY exit code 10 skips; any other code (a crash, a missing interpreter) takes the dump
  # away from the NAS (more than 24 h behind) the vault holds every dump until the NAS confirms
  # it: at most one a day then. WAL and base backups carry on below, so rewind is unaffected.
  echo "osiris_backup: skipping this dump (away from the NAS, one dump a day)" >&2
else
  # THE VAULT IS CANONICAL, backups/ IS A THIN LOCAL CACHE: backups/ keeps one day, the
  # vault owns retention. One write, straight to the vault: no more dump-then-rsync-mirror
  # two-copy dance, and no more separate hardcoded "keep 57" cutoff drifting out of sync
  # with osiris_prune_ladder.py's own retention plan (now on its own weekly timer, part 1).
  # The vault's retention is that plan's job alone from here on.
  NEW_DUMP="$VAULT/osiris-$(date +%Y%m%d-%H%M%S).dump"
  # -Z0: the custom format UNCOMPRESSED (restic compresses it, and consecutive dumps then dedup:
  # about 45 MB added by a second dump against about 2.8 GB for a gzip one; measured 2026-11-17)
  if ! docker exec "$PG_CONTAINER" pg_dump -U osiris -d osiris -Fc -Z0 > "$NEW_DUMP"; then
    echo "osiris_backup: pg_dump failed — removing the partial dump, continuing with the rest of this run" >&2
    rm -f "$NEW_DUMP"
    NEW_DUMP=""
  fi
fi

# the repo bundle: all refs, atomic replace (never a half-written only-copy). `||`-
# terminated (2026-09-09 fix, from an investigation into a related failure): under
# `set -e` a bare `cmd1 && cmd2` statement that fails aborts the WHOLE script right
# there, never reaching the hardlink/WAL-pull sections below. This is exactly the
# failure mode a still-present transcript-archive `tar` call (since retired) hit live
# on 2026-09-08 16:30 CDT, leaving 465 WAL segments stuck staged in the container for a
# full 6-hour tick. A bundle refresh failing today would have been the SAME class of
# silent, total outage for every duty below it; this line is now the last one in the
# script that could still cause it, so it gets the identical treatment.
git -C "$REPO" bundle create "$VAULT/osiris-repo.bundle.new" --all 2>/dev/null \
  && mv "$VAULT/osiris-repo.bundle.new" "$VAULT/osiris-repo.bundle" \
  || echo "osiris_backup: git bundle refresh failed — leaving the previous bundle in place, continuing" >&2

# backups/ HARDLINKS the vault's own new dump (same filesystem, free: never a second
# copy of the bytes) purely for fast local access; ITS OWN retention is a fixed, small
# "keep the last two dumps" cutoff (the dump is daily now), nothing more. This is a CACHE, not a second
# archive. `ln` falling back to `cp` covers the rare case of $DIR and $VAULT crossing a
# filesystem boundary (a hardlink can't span one; a plain copy still can).
if [ -n "$NEW_DUMP" ]; then
  ln "$NEW_DUMP" "$DIR/$(basename "$NEW_DUMP")" 2>/dev/null \
    || cp "$NEW_DUMP" "$DIR/$(basename "$NEW_DUMP")"
fi
ls -1t "$DIR"/osiris-*.dump 2>/dev/null | tail -n +3 | xargs -r rm -- || true

# THE TRANSCRIPT VAULT IS RETIRED: once the round-trip proof passes, the transcript
# archive line leaves osiris_backup.sh; the DB backups (WAL + the retention plan) carry
# the histories. This block used to tar ~/.claude/projects + every seat's .crush store
# into weekly incremental chains, dead weight now that the soul store (soul_lines)
# already holds every Claude Code session byte-exact, INSIDE the pg_dump this same
# script already takes above, and the round-trip proof (osiris_preflight.py --drill,
# weekly) keeps proving that's still true. Already-existing tarball chains from before
# this retirement stay in the vault untouched here; they thin over time under
# osiris_prune_ladder.py's own plan_prune_transcript_chains (still live, still tested:
# pruning an ALREADY-CREATED chain is a different concern from CREATING new ones, and
# this retirement only touches the latter) once a human clears them via --apply.
# Crush's own .crush stores lost their tar coverage here too, unrelated to soul_lines
# (piece 1's own scope was claude-code only): a real gap, tracked rather than silently
# reintroduced later.

# THE WAL PULL IS NOT HERE ANY MORE: it is scripts/osiris_wal_pull.sh on its own 15 minute timer
# (osiris-wal-pull.timer). A full dump of a database this size takes a long time and a lot of IO,
# and the pull of completed WAL segments out of the container is small, so tying the two to one
# timer made the cheap, time-critical job wait behind the slow, heavy one.

# A HOLE IN THE ARCHIVED WAL ends every point-in-time restore at that moment, and nothing else
# notices. A new base backup starts an unbroken run again, so take one now instead of on Sunday.
HOLES="$("$REPO/.venv/bin/python" "$REPO/scripts/osiris_wal_holes.py" "$VAULT")" && RC=0 || RC=$?
if [ "$RC" -eq 10 ]; then
  if bash "$REPO/scripts/osiris_base_backup.sh"; then DONE="A new base backup was taken: from now on every moment can be restored again."
  else DONE="A new base backup was tried and FAILED: until one is made, no later moment can be restored."; fi
  "$REPO/.venv/bin/python" "$REPO/scripts/osiris_alarm.py" --from backup \
    "BACKUP HOLE: archived log files since the last base backup are missing or empty, so a restore to a moment stops there: $HOLES. $DONE The daily full copies are not affected." || true
elif [ "$RC" -ne 0 ]; then
  echo "osiris_backup: the check for holes in the archived WAL could not run (exit $RC)" >&2
fi
