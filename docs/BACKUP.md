<!-- topic: operations -->

# Backups

**Installed with `./osiris setup`? You need only this:**

```bash
./osiris setup --backup          # make a copy
./osiris setup --backup-status   # is there a copy, and how old
./osiris setup --restore FILE    # put one back
```

Nothing makes copies on a schedule in such an install. Do not run `osiris deploy` there: it is for the
layout in [`TEAM.md`](TEAM.md). The details of the three commands are in
[`CLI.md`](CLI.md#osiris-setup).

**The rest of this page is for that team layout**, with Postgres in a container called `osiris-pg`. Its
backups run on timers and have two layers:

- the **vault**, a folder on the same machine that is always there, and
- **offload targets**, copies of the vault somewhere else: a USB drive, a NAS, a cloud store. They may be
  out of reach at times.

Words used below: a **dump** is the whole database in one file; the **write-ahead log** is Postgres's
record of every change since; a **base backup** is a copy of the database's files that the log can be
played onto, to reach any moment since; **restic** is the program that keeps encrypted, repeated-content
copies (install it for any offload target, a local drive too); the **desk** is the list of what waits
for you in the console.

## The vault

Everything below writes into `$OSIRIS_VAULT` (default `~/osiris-vault`), on a schedule, without
anything to do by hand once `osiris deploy` has installed the timers:

| What | Schedule | Unit |
|------|----------|------|
| Postgres dump (`pg_dump -Fc -Z0`: custom format, not compressed, so that restic can store repeats cheaply) | daily at 04:30 | `osiris-backup.timer` |
| Write-ahead log pull (completed segments from the database container into the vault) | every 15 minutes | `osiris-wal-pull.timer` |
| Weekly base backup (`pg_basebackup`, for point-in-time recovery) | Sunday 02:00 | `osiris-base-backup.timer` |
| Prune schedule: mail the dry-run plan | every day 15:00 (only if there is something to remove) | `osiris-prune-manifest.timer` |
| Prune schedule: actually delete, if the plan is clear | every day 14:00 | `osiris-prune-apply.timer` |
| Weekly point-in-time restore drill (marks the base backup verified; then applies the prune plan if clear) | Sunday 05:30 | `osiris-pitr-drill.timer` |
| Weekly preflight check | Monday 05:00 | `osiris-preflight.timer` |
| Offload to every present target (see below) | every 15 minutes | `osiris-offload.timer` |
| Bounded restore test of off-box repositories (see below) | hourly, runs only when due | `osiris-restore-drill.timer` |
| Repository history thinning plan (plans and tells the desk, never deletes) | Sunday 04:10 | `osiris-repo-thin.timer` |
| Check that each recovery key still opens (see [KEYS.md](KEYS.md)) | every day 09:20 | `osiris-envelope-check.timer` |
| Time Machine drill (reads the NAS only, never applies a restore) | looks every day at 11:20, runs about once a month | `osiris-time-machine-drill.timer` |

Each day's plan is applied at 14:00 the next day unless its notice is dimmed. The weekly restore
drill also applies the plan when it passes, on purpose: retention of write-ahead log segments
anchors on the newest base backup that has passed the drill.

Each dump also refreshes a full copy of the repository's version history into the vault, and
a local cache of the last 2 dumps stays in `backups/` for fast access without touching the
vault. Completed write-ahead log segments are compressed (zstd, verified against the source)
as the database archives them, then pulled out of the database container's own archive
directory into `$OSIRIS_VAULT/wal_archive` once safely captured. A segment is a full 16 MB on
disk however little of it holds data, and the database closes one at least every five
minutes, so compressing at the source is what keeps the archive small. Recovery reads
compressed and plain segments.

### What is kept

Until a base backup has passed the weekly restore drill, dumps and base backups thin like this: all of
them for 48 hours, one a day up to 30 days, one a week up to a year, then one a month.

Once one has passed:

- **Dumps in the vault**: all from the last 24 hours, one a day up to 3 days, then none. A dump newer
  than the verified base backup is always kept.
- **Base backups**: the newest verified one and everything newer, with the write-ahead log from its start.
- **Dumps in `backups/`**: one older than 24 hours goes once the vault holds it.

If an offload target is set up, no file leaves the vault until an offload that began after the file was
written has succeeded.

A dry run is the default. Nothing is deleted on a schedule
without a human's word given in advance: the daily plan is mailed to the desk as a decision to
review, and the apply step deletes only if that plan is at least 20 hours old, was never marked
stale and its checks are clear. Marking the plan stale (or dimming its notice) before 14:00 is how
you stop that day's deletion. See [`CLI.md`](CLI.md) for running the same tool by hand.

## Offload targets

An offload target is a copy of the vault's data sent somewhere else: a second drive, a
network share, a cloud bucket reached through restic. Each one is tracked as one row in the
`backup.offload_targets` setting:

```json
{"name": "nas", "kind": "restic", "path_or_url": "sftp:nas.local:/backups/osiris",
 "expected_mountpoint": null, "schedule": "*:0/15", "enabled": true}
```

| Field | Meaning |
|-------|---------|
| `name` | a stable label you address the target by everywhere else (must be unique) |
| `kind` | `local` (a mounted drive) or `restic` (a restic repository, reachable over sftp, s3, or a similar transport) |
| `path_or_url` | a filesystem path (`local`) or a restic repository address (`restic`) |
| `expected_mountpoint` | required for `local`: the mount point the presence check looks for. Must be absent for `restic`: an address names its own reachability, and there's no local mount point concept to check |
| `schedule` | an informational schedule string. The actual runner ticks on its own fixed schedule, described below; this field only documents intent |
| `enabled` | whether the runner should ever touch this target at all |

Presence means something different per kind, on purpose. A `local` target gets a real, live
check against `expected_mountpoint`, because whether a USB drive is plugged in right now is
knowable without touching the network. A `restic` target's presence is deliberately left
unchecked when settings are read: reachability over a network is not something this
component probes just by reading your configuration. You find out whether a restic target is
actually reachable by watching whether it is actually receiving backups (see the section on
results below), not through a live network check baked into every settings read.

`osiris backup-settings write` still checks a restic address's shape when you save it, with
no network call ever made. It has to start with a scheme restic actually understands (`s3:`,
`b2:`, `sftp:`, `rest:`, `rest:http:`, `rest:https:`, `swift:`, `azure:`, `gs:`, `rclone:`)
or be a plain local or relative path. A malformed address is refused before it's ever saved,
well before the runner would try and fail against it.

## The opportunistic offload runner

```bash
osiris offload-runner tick [--vault PATH] [--json]
```

Runs every 15 minutes on its own schedule (also safe to run by hand any time). For each
enabled target:

- A `local` target that is not present right now, for example a drive that's unplugged, is
  skipped silently. No error, no result recorded. This is the ordinary, expected state for
  an intermittent target, not a failure.
- A `local` target that is present, or any `restic` target (always attempted, with no
  presence check first), gets a real restic backup run. If the repository looks
  uninitialized, it is set up first, then the backup itself runs.

Around those backups, every tick also does two things by itself:

- **Copies the recovery file off the machine.** Before any backup runs, the security-key
  recovery file (which also carries the backup password, wrapped so only your security key
  can open it) is copied into the vault (`osiris-recovery/`) and, as a PLAIN file, beside
  every present target: `<mountpoint>/osiris-recovery/` on a local drive, or an
  `osiris-recovery/` folder next to the repository on an `sftp:host:/path` target (over
  ssh, never prompting). It has to be a plain file because a copy inside a restic
  repository would need the very password it protects. Other restic backends (`rest:`,
  `s3:`, ...) cannot hold a plain file and are reported as such. A copy that already matches
  is left alone. Enrolling recovery and deploying copy it immediately, without waiting for
  a tick. The sftp copy uses the real `sftp` client in batch mode (the same subsystem restic
  uses, so it works for a NAS account with no shell), never prompts, and needs the host to be
  trusted and a key to be present already, exactly as for restic. `OSIRIS_SSH_CONFIG` names a
  dedicated ssh config file for it when you do not want to use `~/.ssh/config`. The setup stepper shows "Recovery copy off-box" until a target holds the current
  file. To use a copy on a new machine: `osiris soul-key recover --recovery-file PATH`.
- **Does NOT run the restore test.** That has its own timer (see "The scheduled restore
  test" below), so a drill can never delay a backup.

Every attempt, success or failure, writes a small result record keyed by target name to
`~/.local/state/osiris/offload_receipts.json`:

```json
// success
{"last_successful_offload": "2000-01-01T04:00:00Z", "last_attempt_at": "2000-01-01T04:00:00Z", "last_error": null}
// failure: a prior success is never overwritten by a later failure
{"last_attempt_at": "2000-01-01T04:15:00Z", "last_error": "restic backup failed: repository locked"}
```

A failed attempt never erases an earlier successful one. Each record merges new fields in
rather than replacing the whole thing, so the last time a target actually worked always stays
visible, even through a run of later failures. `osiris backup-status` reads these records
directly, so the last successful offload for any target is always one command away.

The restic password, a separate credential from the soul key described in
[`KEYS.md`](KEYS.md), comes from `osiris restic-key init`. If it's missing entirely, the
whole run refuses with one clear error rather than failing separately for every target:

```
osiris offload-runner tick: no restic repository password found, run `osiris restic-key
init` once, by hand, in your own terminal
```

## `osiris backup-status [--vault P] [--backups P] [--json]`

A single live health check covering everything above, in one call:

```json
{
  "as_of": "...",
  "timers": [ /* 6 entries: dumps, WAL pull, base backups, prune plan, prune apply, preflight,
                each with its shipped schedule, any manual override, and live service state */ ],
  "vault": { "dumps": {"count": N, "newest_at": "...", "newest_size_bytes": N},
             "base_backups": {"count": N, "newest_at": "..."},
             "wal_segments_kept": N, "wal_segments_prunable": N },
  "disk": { "free_bytes": N, "free_gb": N, "headroom_ok": true },
  "ladder": { "hot_window_hours": 48, "daily_window_days": 30, "weekly_window_days": 365 },
  "prune_manifest": { "clear_to_apply": true, "reason": "..." },
  "pitr_drill": { "wired_to_a_timer": true, /* and the state of its unit */ },
  "offbox": { "wired": true, "offload_targets": [ /* with presence and result fields merged in */ ] }
}
```

Each section degrades independently to a plain error notice on its own failure. A vault
that's unreachable doesn't blank the timer or prune sections too. This is the same
information the console's Backups page shows, called
directly here so the command line can override `--vault`/`--backups` for a test or a
non-standard setup.

## `osiris backup-settings <get|write> ...`

`get` needs no special permission: anyone can read the live configuration. `write` needs
either direct administrator permission or a standing rule naming `'backup_settings'`, and
always needs `--because` (a bare write with no stated reason is refused).

```bash
# add a local, intermittent target (a large external drive)
osiris backup-settings write \
  --offload-add big-drive --offload-kind local --offload-target /mnt/big-drive/osiris \
  --offload-mountpoint /mnt/big-drive --offload-schedule "*:0/15" \
  --because "adding a large drive as an offload target"

# add a restic target reached over the local network
osiris backup-settings write \
  --offload-add nas --offload-kind restic --offload-target "sftp:nas.local:/backups/osiris" \
  --offload-schedule "*:0/15" --because "NAS restic target"

# drop a target
osiris backup-settings write --offload-remove big-drive --because "retiring the old drive"

# reschedule just one timer, leaving the rest untouched
osiris backup-settings write --timer osiris-backup.timer="*-*-* 03:30:00" \
  --because "shifting the dump schedule"
```

`--offload-add` always needs `--offload-kind` and `--offload-target`, plus
`--offload-schedule` (every target must carry a non-empty schedule). A `local` target
additionally needs `--offload-mountpoint`. `--offload-add`/`--offload-remove` read the
current list of targets, change only the one named target, and write the whole list back:
every other target is left untouched. `--timer UNIT=ONCALENDAR` (repeatable) merges into the
current timer configuration, touching only the named unit. The raw
`--timer-schedules`/`--offbox-repositories` flags remain for a full-replace scripted write,
and `--offbox-repositories` is deprecated in favor of the `--offload-*` flags above.

## The scheduled restore test

`osiris-restore-drill.timer` runs `osiris offload-runner drill` every hour; a pass finds
nothing due almost always and costs a few file reads. For each present target that has a
successful offload, a restore test runs straight after the first one, then every 7 days
(retrying no sooner than 6 hours after a failure). The test is BOUNDED, so it can run on a
laptop without moving gigabytes: a `restic check` with a read-data subset (2 GB of the stored
data, picked at random, re-hashed), the header of the newest database dump streamed out and checked, and a
restore of the recovery file plus a few small files (preferring transcripts, a different
random few each time) with `--verify`, which re-hashes every restored file against the
repository, and a size check. The whole test has a budget of about 15 minutes and the pass a hard stop,
and the unit runs at low priority. A repository with no snapshots, a damaged one, or a dump
that does not look like a dump all fail. Results feed the setup stepper.

The full restore stays as a manual door: `osiris soul-key restore-drill --full` restores the
whole latest snapshot into a scratch directory (it can move gigabytes). Without `--full` the
same command runs the bounded test.

## The restic password

See [`KEYS.md`](KEYS.md#the-restic-password) for the full custody mechanism behind `osiris
restic-key init`/`status`. It's a completely separate secret from the soul-store encryption
key. It protects the restic repository's own encryption, nothing about the vault on disk.

## The Time Machine: look at a past moment, and bring one item back

A backup you cannot look into is a hope. The Time Machine opens any past moment of the
database in a separate, throwaway copy, lets you browse it, and, when you find something that
has gone missing or been changed, copies that ONE item back into the live graph. It never
overwrites history: a restore only adds new rows, and says where they came from.

### Open a moment

In Settings, Backups, "Browse a past moment" (or `osiris time-machine moments` to list them,
and the console's `/time-machine/*` routes behind it). Pick a moment and start it; the status
line says what it is doing and how long the throwaway has left. Only one is open at a time,
it lives two hours (you can add two more hours once), and it removes itself.

| Kind | What it is | Where it comes from |
|------|-----------|---------------------|
| Dump | The database as of one nightly (or extra) dump | This machine's vault |
| Dump (NAS) | An older dump that only the NAS still holds | The NAS, when the home network is reachable |
| Point in time | Any minute inside a window you pick, rebuilt from a base backup plus the log | This machine's vault |
| Point in time (NAS) | The same, for an older window the vault no longer holds | The NAS, when the home network is reachable |

The list shows which windows exist. A time that falls in a gap (no unbroken history was kept) is
refused with the nearest times you can pick instead. NAS moments show "not available" with the
reason when you are away from the home network, and they need the list of NAS backups to have
been built (`osiris time-machine refresh` at home; the weekly thinning run keeps it fresh). The
NAS is only ever read, and a copy is refused while a backup to it is running. It needs free disk
space for the copy: a few gigabytes for a dump, more for an older point in time.

### Browse

Everything is read-only. Search the items of that moment (a thread, a decision, an agent, a seat),
or open one by its id (the first 6 or more characters are enough). An item shows every property
it had, with the ones that were replaced greyed out, and the links in and out. Stored
conversations can be read too (decrypted for you only while you look). Nothing you do here
touches the live graph.

### Plan a restore of one item

Choose "Restore this item". Nothing is written yet: you get a plan, comparing that item then with
the same item now:

- **Copy**: a property the live item does not have. It would simply be added.
- **Skip**: the live item already has the same value. Nothing to do.
- **Conflict**: the live item has a different value from the same source, or a value from another
  source that ties it exactly (same confidence, same time) but differs. Both need your choice,
  because a restored row is written last and would otherwise quietly win a tie. The default for
  every conflict is to keep what is live.
- **Only live**: properties the item has now and did not then. They are never touched.
- **Links**: a link is restored only when both ends exist live. A link that was retired since is
  shown too, so you can choose to bring it back or not. Nothing is ever created just to hold a
  link.
- **Merged since**: if the item was merged into another since, the plan says so, and the
  restore adds to the item it became.

"Would become the displayed value" marks a copied property that would outrank what is live now:
read those before you confirm.

### Apply

Apply needs the plan's **digest**, a short fingerprint of exactly what you were shown. If anything
live changed since, it refuses and you look at a fresh plan: you never apply something you did not
see. You choose keep or restore for each conflict and which links to bring back, then confirm.
This is the one step that writes: it adds the chosen properties and links in one all-or-nothing
step as you, adds a `restored_from` note on the item (which moment, when, what was copied, which
conflicts you kept), and records a `restore` event. Running it again changes nothing. If it was
a mistake, the rows it added are ordinary properties and can be retired like any other.

### What it does not do

It does not restore whole tables or conversations (those are browse-only), it never overwrites or
deletes live history, and it is not reachable from anywhere but this machine. When the two hours
are up the throwaway, its disk and any copy from the NAS are removed automatically.

## Restore drills

Two checks exist, and they check different things:

- **Off-box restore drill**: runs by itself on its own timer (after the first
  successful offload, then weekly, see above); it can also be run by hand:
  `osiris soul-key restore-drill [--repo-url URL] [--full]` (yes, this
  lives under the `soul-key` command; see [`KEYS.md`](KEYS.md)) actually proves a restic
  repository restores. It runs a full integrity check, then a real restore into a scratch
  directory, then confirms real files landed. A clean integrity check alone is not treated
  as proof a backup restores: only real restored content is. Without `--repo-url`, it drills
  every configured off-box repository. It resolves the restic password through the same
  custody ladder the offload runner uses (see "The restic password" above), never from a
  password left set in the calling shell's own environment; it refuses by name, naming the
  fix, when no password resolves anywhere along that ladder.
- **Local restore drill** (point-in-time): runs weekly on `osiris-pitr-drill.timer` against the
  newest base backup in the vault, and marks the base backup verified when it passes.
  `osiris backup-status` shows whether its timer is active.

## In the console

The Backups page, in the left menu, shows whether your work is backed up, when last, where the copies
are and whether they can be restored. Schedules and warnings are in Settings, Backups. See
[`REFERENCE.md`](REFERENCE.md#the-consoles-settings-pane).
