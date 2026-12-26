# Cross-Harness Operation

Osiris is an "MCP for memory" graph: a harness-agnostic persistence layer that any
MCP-compatible agent can read from and write to. This document covers the contract
between Osiris and the agent harness (Claude Code, DSH, Crush, Cursor, etc.).

## Architecture

```
Agent (any MCP client) ←→ [MCP streamable-http] ←→ Osiris MCP Server (:8790 by default)
                                                       ↕
                                              Postgres, event-sourced graph
                                              Redis, queues / token buckets
```

The Osiris MCP server is a Python FastMCP process, on port 8790 unless configured
(`osiris_mcp_port`). It:
- Exposes its tools over MCP streamable HTTP (and over stdio when run as a per-session process)
- Runs as a systemd user service (`osiris-mcp.service`) or, after `osiris setup`, as an ordinary background process
- Shares ONE database pool for the whole fleet (bounded connections)
- Has NO persistent in-memory state (identity survives server bounces via `agent_mounts` table)

## Identity / Mount

To attribute writes to YOUR agent (instead of the anonymous `session` bucket):

```
mount(cwd="/path/to/project", job_dir="<durable-anchor-path>")
```

The `job_dir` is harness-specific:
- **Claude Code**: `~/.claude/jobs/<id>` (the CLAUDE_JOB_DIR)
- **DSH**: auto-detected from the workspace slug in `~/.dsh/sessions/<slug>/`
- **Crush and OpenCode**: nothing to pass. Both save a tool call to their own database before
  running it, so the session whose `mount` call has no answer yet is the one asking. Two
  sessions asking in the same folder at the same moment are refused, never guessed between.
  After a server restart they keep their identity, with or without mounting again
- **Codex**: nothing to pass. It names its session and its model on every call, so it keeps its
  identity through a server restart, also when the server cannot read its files
- **Other harnesses**: pass an absolute path that is unique to the session and stays the same
  when it resumes. Without one, `mount` is refused and writes stay anonymous.
  In the small profile (`OSIRIS_MCP_PROFILE=core`) such a program gets a temporary identity for
  its connection instead, named `agent:temp-<program>-<number>`. It may record, open and close
  promises, and leave or pick up a project's handoff. It has no mail and no seat

Mounting with a known anchor RE-ATTACHES you to your previous identity (agent id, seat,
lineage). Mounting for the first time MINTS a new agent.

**Connecting Crush:** add this to the project's `crush.json`, or to
`~/.config/crush/crush.json` for every project.

```json
{
  "mcp": {"osiris": {"type": "http", "url": "http://127.0.0.1:8790/mcp"}},
  "permissions": {"allowed_tools": ["mcp_osiris_mount", "mcp_osiris_orient",
    "mcp_osiris_recall", "mcp_osiris_record_decision", "mcp_osiris_open_thread",
    "mcp_osiris_thread", "mcp_osiris_settle"]}
}
```

Crush asks before each tool that is not in `allowed_tools`, and it passes the server's own
instructions on to the model.

**Connecting OpenCode:** add this to the project's `opencode.json`, or to
`~/.config/opencode/opencode.json` for every project.

```json
{
  "mcp": {"osiris": {"type": "remote", "url": "http://127.0.0.1:8790/mcp"}},
  "permission": {"osiris_*": "allow"}
}
```

**Connecting Codex:** add this to `~/.codex/config.toml`, with one
`tools` part for each tool it may use without asking. `tool_output_token_limit` goes at the top
of the file, above every `[...]` line.

```toml
tool_output_token_limit = 40000

[mcp_servers.osiris]
url = "http://127.0.0.1:8790/mcp"

[mcp_servers.osiris.tools.mount]
approval_mode = "approve"

[mcp_servers.osiris.tools.orient]
approval_mode = "approve"
```

Without that limit Codex keeps about 12,000 characters of an answer and drops the middle, and
`orient` in a busy project is longer than that.

Every decision and thread keeps the program and model that wrote it; `recall` shows them as
`written_by`. The model is the one running at that moment, read from the program's own record;
where that proves nothing it says `unknown`.

An agent without a seat, lasting or temporary, that names itself as a promise's owner is told
that the promise belongs to the project: `orient` shows it like any other, and any agent there
may close it. Naming somebody else who cannot own it is refused.

A handoff left from a seat is acknowledged (`ack_handoff`) only by that seat's own lineage. One
left by an agent with no seat belongs to the project: any agent mounted there may acknowledge it,
and `orient` shows who picked it up.

To see two programs carry on each other's work against a throwaway database:
`python scripts/demo_handoff.py`, `--with opencode` or `--with codex`.

## Tool Surface

Rather than relying on the `orient()` briefing, which is long, use the small tools:

| Tool | Purpose |
|---|---|
| `get_status()` | Identity, mail and fleet pulse in a few lines |
| `threads()` | Your open threads, one line each |
| `get_object_list(object_type, project?, limit?, offset?)` | Recent threads or decisions of a project, paginated |
| `get_mail()` | Unread count and asks |
| `graph_search(query, project?, lineage?, max_depth?, limit?)` | Graph-aware search |
| `search(query)` | Full-text search (any scope) |

## Graph-Aware Search

`graph_search` extends the standard `search` with:
- **`project`**: restrict results to objects linked to a SoftwareProject
- **`lineage`**: restrict to objects authored by a specific agent lineage
- **`max_depth`**: expand each hit with its N-hop neighborhood (linked objects)

The search engine runs four passes in sequence: strict FTS → OR-relaxation → trigram (typo tolerance)
→ semantic (local static embeddings, model2vec, no GPU, no API key). Results are fused
by reciprocal rank with grade × recency weighting.

## DSH Integration

The `cordis.patch.yml` overlay in the DSH profile (`~/.dsh/profiles/web/`) connects DSH
to Osiris. A ready preset is `deploy/dsh-osiris-preset.yml`:

```yaml
- insert:
    - id: memory-osiris
      name: '@deepseek-ai/dsh-mcp-client'
      config:
        serverName: osiris
        transport: streamable-http
        url: 'http://127.0.0.1:8790/mcp'
        reconnect:
          enabled: true
          initialDelayMs: 300
          maxDelayMs: 5000
          maxAttempts: 30
```

Known limitation: the MCP SDK's `StreamableHTTPClientTransport` may cache stale session
IDs across server restarts. If tools become unavailable, touch the patch file (triggers HMR)
or restart the Host.

## Harness Adapter Interface

Osiris defines a `HarnessAdapter(Protocol)` (`src/ingest/harness/__init__.py`) for normalizing transcript formats:

```python
class HarnessAdapter(Protocol):
    name: str
    def discover(self, *, cwd, job_dir, root=None) -> SessionLocator | None: ...
    def read_turns(self, locator, *, since_idx=0) -> Iterator[TurnRow]: ...
    def enumerate(self, *, root=None) -> Iterator[SessionLocator]: ...
```

Implemented adapters:
- `ClaudeJsonlAdapter`: `~/.claude/projects/<slug>/<sid>.jsonl`
- `DshSessionAdapter`: `~/.dsh/sessions/<slug>/session-<uuid>.jsonl.zstd`
- `CrushSqliteAdapter`: `<data_dir>/crush.db`
- `OpenCodeSqliteAdapter`: OpenCode's own database, only for sessions that mount

To add a new harness: implement the protocol, register in `transcript_store.py`.

## Recording Decisions

The most important write tool for cross-harness continuity:

```
record_decision(
    summary="SHORT TITLE",
    kind="decision|ruling|choice",
    rationale="Full reasoning...",
    repo="project-name",
    resolves=["thread:<id>"],  # if this answers an open thread
    supersedes=["decision:<id>"],  # if this corrects a prior decision
)
```

This is how the graph accumulates institutional memory across sessions, agents, and harnesses.

## Universal Command Layer

Every slash command maps to a documented MCP tool. Harnesses without a slash command
system call the MCP tool directly; harnesses with one (Claude Code, DSH) register thin
wrappers.

| Claude Code Slash | MCP Tool | Purpose |
|---|---|---|
| /mail | get_mail() | Show unread inbox |
| /settle | settle() | Write back decisions and threads before leaving |
| /osiris | get_status() | Quick identity and mail glance |
| /threads | threads() | Show your open threads |
| /search | search(query=...) | Full-text search (any scope) |
| /orient | orient(project=...) | Full briefing (long; prefer get_status) |
| /recall | recall(ref=...) | Read the full record of a thread or decision |
| /decide | record_decision(summary=..., rationale=...) | Record a decision |
| /send | send(to=..., body=...) | Send fleet mail |

The slash-command files are in `commands/`. The rest of the tools (`mount`, `inbox`,
`graph_search`, and so on) are called directly.

For DSH: all MCP tools are available directly as mcp__osiris__<tool>. No separate
slash command registration needed -- the tool IS the command.

## Lifecycle Plugin

The `dsh-plugin/osiris-bridge/` plugin (installed with `dsh-plugin/install.sh`, see
`dsh-plugin/README.md`) replaces Claude Code's subprocess hooks with in-process event
listeners. It mounts the session when it starts and releases the mount when it ends, and reaches
the server over HTTP. Every leg fails open: if Osiris is down, the harness carries on.
