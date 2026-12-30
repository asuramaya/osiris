<!-- topic: operations -->

# Keys: the soul key and the backup password

Osiris keeps two secrets at rest. They are managed the same way (`osiris <name>-key <action>`) and
protect different things.

| Secret | Protects | Command |
|--------|----------|---------|
| **soul key** | every stored transcript line, encrypted at rest | `osiris soul-key ...` |
| **backup password** | the restic repositories of off-box backups | `osiris restic-key ...` |

## What the soul key protects

The soul store holds every raw transcript line any connected agent program has written, in two
tables: `soul_lines` and `soul_lines_cold` (older lines, compacted). The content column is
encrypted with Fernet, a standard symmetric scheme, so reading the database files alone does not
reveal a transcript.

The memory server and the worker read the key once, when they start. **If there is no key, both
refuse to start** and name the fix (`osiris soul-key init`). A key given in the environment
variable `OSIRIS_SOUL_KEY` takes precedence; it is meant for tests and emergencies.

## Where the key is kept

`osiris soul-key init` chooses the first method that works, or you force one with `--backend`:

1. **`host+tpm2`**: a `systemd-creds` credential bound to this machine and its TPM2 chip. It needs
   your user in the `tss` group (`sudo usermod -aG tss $USER`, then log in again). `init` prints this
   hint instead of running it. Once you are in the group, an existing `host-cred` key is moved onto
   the chip by itself, or at once with `osiris soul-key reseal`. The key does not change, so nothing
   is re-encrypted.
2. **`host-cred`**: the same credential bound to the machine alone. This is the default on a
   machine with systemd.
3. **`file`**: a file only you can read. Used on a machine without systemd, and by `osiris setup`
   (it runs `soul-key init --backend file`).

| File | What it is |
|------|-----------|
| `~/.config/credstore.encrypted/soul.key` | the sealed key (`host-cred`, `host+tpm2`) |
| `~/.config/osiris/soul.key` | the key itself (`file` only) |
| `~/.config/osiris/soul.key.meta.json` | which method sealed it; never the key |
| `~/.config/osiris/soul.key.legacy` | the old key, only while a rotation is under way |
| `~/.config/osiris/soul.key.recovery.json` | the recovery envelope (see below) |

The units load the credential with `ImportCredential=soul.key`, so a service gets the key in memory
before it starts. `--path` overrides where the key file is looked for.

## First install

Nothing to do for the key. `osiris deploy` creates the soul key and the backup password when they
are missing, before it restarts services (run it as the user the services run as, not root). The
worker then encrypts, in small throttled batches, any rows written before there was a key;
`osiris soul-key status` shows its progress. The one step that needs a person is the recovery
envelope:

```bash
osiris soul-key enroll-recovery     # a FIDO2 security key: PIN and a touch
osiris soul-key verify-recovery     # optional: proves recovery works, changes nothing
```

Losing the key with no recovery path makes every stored transcript unreadable. `osiris soul-key
envelope list` shows how many recipients can open it; have at least two.

## The recovery envelope

`soul.key.recovery.json` holds the soul key (and the backup password) wrapped so that any one of
several recipients can open it. A recipient is a FIDO2 security key (PIN and touch) or a recovery
code written down once and kept offline. Losing one recipient never locks the store.

```bash
osiris soul-key envelope list                 # who the key is sealed to
osiris soul-key envelope check                # look the file over, opens nothing
osiris soul-key envelope add-key  [--label L] [--proof ID]  # seal to one more security key
osiris soul-key envelope add-code [--label L] [--proof ID]  # seal to a recovery code, shown once on screen
osiris soul-key envelope remove  --recipient ID [--proof ID]  # never the last one; the last security key only with --allow-no-hardware
osiris soul-key envelope verify  --recipient ID   # prove one recipient opens it
osiris envelope-drill                         # prove every recipient opens it
```

Only you can open a recipient, at a terminal. A daily check puts a line on the desk when a
recipient has not been proven lately.

**Adding or removing a way in needs a proof.** `add-key`, `add-code` and `remove` first ask you to prove it is you: touch a
security key that is already in the envelope, or, if that key is lost, type one of its recovery codes
(name it with `--proof ID`; the first security key is used when you do not). The key that proof opens
is the one that gets sealed, never the key this computer holds for unattended use, and nothing is
written without it. The console asks the same, at both doors. The first security key of a new
computer is still enrolled with `enroll-recovery`, which asks for no earlier proof because there is
none.

**If every security key and every recovery code is lost,** nothing can be added or removed with these
commands: they cannot be proven. The key on this computer still opens the store. Run
`osiris soul-key rotate`, which needs no proof, so that every copy taken before is useless, then
enroll again (see Rotating the key below).

**Every add and every removal is told to you.** One line goes to the desk (For you) in plain words:
what was added or removed, its label, when, from the terminal or the console, and what to do if it
was not you (remove it, and change the master key with `osiris soul-key rotate`, because a copy that
was taken stays good). It is written down on this computer before the change is made, and kept
until it has reached the desk, so a database that is away only delays it. The daily check also
compares who is in the file with who it saw last, so a change made past our commands (the file edited
by hand, an old copy put back) is told too, in the same words.

**What this stops and what it does not.** It stops accidents and casual misuse: an add by a script
or by someone at your open terminal who does not hold your key. It does not stop somebody who
controls your user account on this computer: they can read the key file and the recovery file, and
could edit the recovery file by hand. That case is what the notice is for: you are told, and you
rotate the key.

The recovery file is not secret to copy: opening it needs your security key and PIN, or the code.
The offload runner copies it off the machine on every tick, into the vault and beside every present
backup target (see [BACKUP.md](BACKUP.md#the-opportunistic-offload-runner)).
`osiris soul-key status` shows how many places hold the current file (`recovery.off_box_copies`).

## Rotating the key

Rotation takes two steps because a running process caches the key until it restarts:

```bash
osiris soul-key rotate             # mint a new key, re-encrypt every row that exists now
# restart the memory server and the worker
osiris soul-key rotate             # run again (safe) to sweep rows written in between
osiris soul-key rotate --finish    # destroy the old key, only if nothing is left under it
```

`--finish` refuses unless a fresh check finds zero rows under the old key and zero broken rows.
Then enroll recovery again: the old recovery file holds the old key. `enroll-recovery` refuses while
that file exists, so first move `~/.config/osiris/soul.key.recovery.json` aside, enroll, and add your
other recipients again with `envelope add-key` or `envelope add-code`.

## Recovering on a new machine

```bash
osiris soul-key recover
```

reads the recovery file, asks for your security key (PIN and touch), checks the
recovered key against the fingerprint stored in the file (a mismatch stops it) and seals the key
under the new machine's own credential, with the backup password if the file carries one. On a
machine that lost everything, copy the recovery file from a backup destination (the
`osiris-recovery/` folder beside each target) and run
`osiris soul-key recover --recovery-file PATH`. It refuses if a key already exists.

Enrolling and recovering with a security key are also offered in the console's Backups page, under
"Keys and recovery codes". A browser only allows security keys on a secure page, and plain HTTP counts as secure only
for the name `localhost`, so open the console at `http://localhost:8011` for that. The console says
so when you do not.

## Everyday operation

```
osiris soul-key <status|init|rotate|reseal|restore-drill|enroll-recovery|verify-recovery|recover|envelope> [flags]
```

| Action | Does |
|--------|------|
| `status` | storage method, key age, rotation state, recovery paths and whether they are current, the last recovery check, and the progress of background encryption and compression. Instant. `--exact` counts the still-plain rows exactly (decrypts every row; can take minutes). Never prints the key |
| `init` | mint the first key by hand; refuses if one exists. `--restart` restarts the services after; `--quiet` prints one line |
| `rotate` | see above |
| `reseal` | move the key onto this machine's TPM after joining the `tss` group |
| `enroll-recovery`, `verify-recovery`, `recover`, `envelope ...` | recovery; asks for your PIN and touch |
| `restore-drill` | prove that an off-box backup repository restores; `--repo-url URL` drills one, `--full` restores the whole latest snapshot (can move gigabytes) |

Other flags: `--path P`, `--backend host-cred|host+tpm2|file` (`init` and `recover`),
`--owner USER` (`init`, for a service account), `--print-recovery` (`init`, `rotate`: also print a
one-time secret), `--json` (one machine-readable line).

No memory tool offers any of these actions to an agent. `enroll-recovery`, `verify-recovery`, `recover`
and `envelope` ask for your PIN and a touch, or for a recovery code. The console, which listens on this
machine only, offers `status`, `init`, `rotate`, `restore-drill`, enrolling, recovering and the
envelope.

## Encryption of old rows, and compression

When a key exists and plain rows remain, the worker encrypts them in the background: bounded
slices every 30 seconds, at most half the time on the database, resuming after a restart.

A line is compressed (zstd) before it is encrypted, inside the encryption, in a versioned envelope
(`ZS1`); a second form (`ZS2`) uses a dictionary trained on the store's own lines once it holds
5,000 of them, and the dictionary is itself stored encrypted. Plain, `ZS1` and `ZS2` lines are read
by the same code. The worker re-encodes old lines in the background; `status` shows `compression`.
Rows the current key cannot open are skipped and counted, never changed, and each update compares
the stored bytes first, so a rotation or a live write is never overwritten.

- The table's file on disk shrinks at the next `VACUUM FULL` or `pg_repack`, not during this pass.
- It is one-way: a build without the reader cannot read a re-encoded row. To stop new slices before a
  rollback set `OSIRIS_SOUL_RECOMPRESS_DISABLED=1` in the worker's environment; to keep new lines in
  the plain form set `OSIRIS_SOUL_DICT_DISABLED=1`.

## The restic password

`osiris restic-key <status|init>` manages the second secret under the same three storage methods
(sealed credential `~/.config/credstore.encrypted/restic.password`, or a file with `--backend
file`; `--path P` overrides). It protects the restic repositories of off-box backups
([BACKUP.md](BACKUP.md)), nothing else. It is a random passphrase, never derived from the soul key,
so rotating one never changes the other.

`osiris deploy` creates it when missing and adopts an existing one without replacing it.
`enroll-recovery` also wraps it into the recovery envelope, so one recovery brings back both;
enroll again after rotating the soul key (see above). There is no `rotate` for this password.

```bash
osiris restic-key init      # mint it by hand; refuses if one exists
osiris restic-key status    # method and presence, never the password
```

## The Backups page (keys and recovery codes)

The console's Backups page has a "Keys and recovery codes" part with the key's status (present, method, age,
recovery paths) and buttons for the actions above. See [CONSOLE.md](CONSOLE.md#backups) and
[REFERENCE.md](REFERENCE.md#the-consoles-settings-pane)
and [DEPLOY.md](DEPLOY.md).
