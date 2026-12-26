# The DSH plugin

`osiris-bridge/` is a plugin for the DeepSeek Harness (DSH). It registers each DSH session with Osiris
when it starts and releases it when it ends.

The plugin must sit inside the harness's own workspace to build, and that is somebody else's
repository. So this copy is the original, and `install.sh` puts it into your checkout of the harness
(by default `~/code/deepseek-harness`).

## Install

```sh
dsh-plugin/install.sh [/path/to/deepseek-harness] [/path/to/dsh/profile]
```

Idempotent, and safe — required, in fact — to re-run after every upstream pull. It
copies the nine sources, applies `harness-overlay.patch`, links + builds through pnpm,
declares the profile dependency, and probes `/automount`.

Then merge `deploy/dsh-osiris-preset.yml` into `~/.dsh/profiles/web/cordis.patch.yml`
and **restart DSH** — HMR does not reliably pick up a newly registered plugin, so a
restart is the sure way.

## The two moving parts

**`osiris-bridge/`** — the package. Four legs, every one fail-open:

| event | what it does |
|---|---|
| `agent/session-start` | resolves the durable anchor via `sessionPersistence.locate()`, POSTs `/automount` |
| (same turn) | binds the shared MCP connection by executing `mcp__osiris__mount` once through `ctx.tools.execute` |
| (same turn) | injects the server-rendered whisper as a plugin-sourced snapshot message |
| `agent/disposed` | POSTs `/session-end` |

**`harness-overlay.patch`** — the ten tracked-file edits the harness needs to *know*
the package exists: `tsconfig.host.json` project reference, the `packages/experimental`
README index (3 locales), the generated doc catalogs (5 files), `pnpm-lock.yaml`.
Regenerate with `git -C <harness> diff > dsh-plugin/harness-overlay.patch`.

## Known limits, stated rather than discovered later

- **Requires the jsonl session-persistence backend.** On SQLite, `locate()` yields no
  per-session artifact, the anchor is `undefined`, no bind happens, and the bridge
  degrades to an honest note. That is the designed failure, not a bug to hunt.
- **One shared MCP connection.** Concurrent depth-0 sessions interleave attribution.
- **No re-bind after an MCP reconnect.**
- **No compaction-succession mint** — a DSH compacted session arrives with a new id.
- **Depth > 0 (subagents) automount but never bind**; they ride the parent's connection.
- `/stop` is not wired to `agent/turn-stopping`.
