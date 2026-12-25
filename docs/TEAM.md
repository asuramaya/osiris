<!-- topic: operations -->

# Running it for a whole team of agents

This page holds the parts of the install guide that a first install does not need. They are for
someone who runs Osiris as a long-lived service for many agents on one box: the DeepSeek
harness plugin, the systemd service files, and the recovery key and off-box backup targets.
Nothing here was deleted; it moved out of [`INSTALL.md`](INSTALL.md).

---

## The DeepSeek harness (DSH)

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


---

## Systemd service files (Production / Local Daemon)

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


---

## Recovery method and backup targets (first run only)

The encryption key and the backup password need no command: `uv run osiris deploy` (step 7) creates
both when they are missing, before it restarts the services, and a background job in the
worker encrypts any older plain-text rows and shows its progress in `uv run osiris soul-key
status`. Only the steps that need you are left. Run each in your own terminal, as the same
user the services run as (your own login user, for the deployment shape used above):

```bash
# 1. Enroll a FIDO2 Security Key as your recovery path (plug it in first). The same
#    enrollment also protects the backup password
uv run osiris soul-key enroll-recovery

# 2. Optional: prove the recovery works. Same PIN and touch, changes nothing
uv run osiris soul-key verify-recovery

# 3. Add your offload targets: a local drive, a network drive, or both (see BACKUP.md)
uv run osiris backup-settings write \
  --offload-add nas --offload-kind restic --offload-target "sftp:nas.local:/backups/osiris" \
  --offload-schedule "*:0/15" --because "first-run offload target"

# 4. Run one offload attempt by hand to confirm it actually reaches the target
uv run osiris offload-runner tick

# 5. Prove the offload target genuinely restores, not just that it accepted a backup
uv run osiris soul-key restore-drill
```

`uv run osiris backup-status` and the console's Settings pane, opened from the command palette or
the header's gear icon, are your ongoing dashboard after this. See
[`BACKUP.md`](BACKUP.md) and [`REFERENCE.md`](REFERENCE.md#the-consoles-settings-pane).

---

