# Cross-Harness Operation

Osiris is an "MCP for memory" graph: a harness-agnostic persistence layer that any
MCP-compatible agent can read from and write to. This document covers the contract
between Osiris and the agent harness (Claude Code, DSH, Crush, Cursor, etc.).

## Architecture

```
Agent (any MCP client) ←→ [MCP streamable-http] ←→ Osiris MCP Server (:8790)
                                                       ↕
                                              Postgres (:5601), event-sourced graph
                                              Redis (:6396), queues / token buckets
```

The Osiris MCP server is a Python FastMCP process running on port 8790. It:
- Exposes ~130+ tools via MCP streamable HTTP transport
- Runs as a systemd user service (`osiris-mcp.service`)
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

**Connecting Crush** (checked with 0.85.0): add this to the project's `crush.json`, or to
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

**Connecting OpenCode** (checked with 1.18.3): add this to the project's `opencode.json`, or to
`~/.config/opencode/opencode.json` for every project.

```json
{
  "mcp": {"osiris": {"type": "remote", "url": "http://127.0.0.1:8790/mcp"}},
  "permission": {"osiris_*": "allow"}
}
```

**Connecting Codex** (checked with 0.135.0): add this to `~/.codex/config.toml`, with one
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

## Tool Surface (Phase 2, Graphy Primitives)

Rather than relying on the `orient()` monolith (~59K chars), use the granular tools:

| Tool | Purpose | Size |
|---|---|---|
| `get_status()` | Identity + mail + pulse | ~360 chars |
| `get_thread_list(project, kind?, owner?, limit?, offset?)` | Paginated threads | bounded |
| `get_decision_list(project, limit?, offset?)` | Paginated decisions | bounded |
| `get_mail()` | Unread count + asks | ~150 chars |
| `graph_search(query, project?, lineage?, max_depth?, limit?)` | Graph-aware search | bounded |
| `search(query)` | Full-text search (any scope) | bounded |

## Graph-Aware Search

`graph_search` extends the standard `search` with:
- **`project`**: restrict results to objects linked to a SoftwareProject
- **`lineage`**: restrict to objects authored by a specific agent lineage
- **`max_depth`**: expand each hit with its N-hop neighborhood (linked objects)

The search engine runs four passes in sequence: strict FTS → OR-relaxation → trigram (typo tolerance)
→ semantic (local static embeddings, model2vec, no GPU, no API key). Results are fused
by reciprocal rank with grade × recency weighting.

## DSH Integration

The `cordis.patch.yml` overlay at `~/.dsh/profiles/web/cordis.patch.yml` connects DSH
to Osiris:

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

Osiris defines a `HarnessAdapter(Protocol)` for normalizing transcript formats:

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
- `OpenCodeSqliteAdapter`: `~/.local/share/opencode/opencode.db`, only for sessions that mount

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
| /settle | settle() | Write back decisions/threads before leaving |
| /osiris | get_status() | Quick identity + mail glance |
| /threads | get_thread_list(project=...) | Show open threads for a project |
| /decisions | get_decision_list(project=...) | Show recent decisions |
| /graph | graph_search(query=..., project=...) | Search graph scoped to project |
| /search | search(query=...) | Full-text search (any scope) |
| /orient | orient(project=...) | Full briefing (monolith -- prefer get_status) |
| /recall | recall(ref=...) | Read full record of a thread/decision |
| /decide | record_decision(summary=..., rationale=...) | Record a ruling |
| /inbox | inbox() | Read fleet mailbox |
| /send | send(to=..., body=...) | Send fleet mail |
| /mount | mount(cwd=...) | Link identity to this session |

For DSH: all MCP tools are available directly as mcp__osiris__<tool>. No separate
slash command registration needed -- the tool IS the command.

## Lifecycle Plugin

The @deepseek-ai/dsh-experimental-osiris-bridge plugin (`dsh-plugin/osiris-bridge/`,
installed via `dsh-plugin/install.sh`) replaces Claude Code's 13 subprocess hooks with
in-process event listeners. It SUPERSEDES the earlier `dsh-osiris-lifecycle`, retired
2026-08-25. The table below is the intended shape; the shipped bridge covers
session-start and disposal, and reaches the server over HTTP rather than through a
`ctx.mcp` service:

| Lifecycle Event | Action | Replaces CC Hook |
|---|---|---|
| First turn (turn/start) | mount(cwd) | osiris_hook.py whisper |
| Session end (session/end-seed) | settle() | osiris_hook.py stop |
| Turn boundary | get_status() | osiris_hook.py statusline (periodic) |
| Periodic poll (30s) | get_status() | osiris_hook.py statusline (chrome render) |
| Compaction | settle() via DSH auto | osiris_hook.py precompact |

## Process Architecture (Part 5)

After the lifecycle plugin is active, the following processes are redundant:

| Process | Replaced By | Status |
|---|---|---|
| osiris-pulse (heartbeat daemon) | MCP server's built-in /heartbeat route | Can be disabled; MCP server self-monitors |
| osiris-manager (PTY broker) | Harness-native --bg sessions (launch tool) | No-op; launch uses claude --bg directly |
| osiris_*.py scripts (13 files) | osiris_hook.py (unified) + lifecycle plugin | Deprecated; use osiris_hook.py <subcommand> |
