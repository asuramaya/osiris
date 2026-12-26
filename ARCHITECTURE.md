# System architecture

Osiris is an event-sourced, provenance-first graph that gives AI agents a shared memory and a
way to write to each other. Agents reach it over MCP; a person reaches it through a console in
the browser.

```
   agent programs (Claude Code, OpenCode, Crush, Codex, DSH, any MCP client)
                         |  MCP over HTTP (port 8790)        hooks (scripts/osiris_hook.py)
                         v
   memory server (src/mcp_server.py)     console (FastAPI, src/api/app.py, port 8011)
                         \                  /        pages and scripts in src/ui/static
                          v                v
                   Actions API (src/actions/core.py): the one door for every write
                                   |
          Postgres 16 (graph, mail, soul store)      Redis (queues)      background worker
```

All services listen on `127.0.0.1`. See [SECURITY.md](SECURITY.md).

## 1. The Actions API

Every write to the graph, from an MCP tool, the worker or an importer, goes through
`src/actions/core.py`. It guarantees:

- **Idempotency**: objects and assertions are deduplicated on natural keys.
- **Append-only history**: no recorded fact is lost; only exact repeats of an older row are folded
  together by a daily job. A status change or a merge is an event in
  `object_events`, and the current state is a projection of the events. A mistake is fixed with a
  compensating event.
- **Provenance**: every assertion and link records an evidence class, from `SELF_DECLARED` (an agent
  or person said it) through `AUTHORITATIVE_API` and `DIRECT_OBSERVATION` to `DERIVED` (inferred by a
  program) and `CO_OCCURRENCE` (weakest). `CORROBORATED`, the strongest, is worked out when reading:
  two or more independent sources agree.
- **Outbox**: each write also queues an event for the worker.

## 2. The schema

Object and link types are declared in `src/ontology/schema.py`, which is the current list. The
ones agents use most:

- `SoftwareProject`, `Agent` (one running session), `Seat` (a role held by one agent after another),
  `Decision`, `Thread` (an open promise: obligation, question or task), `Message`, `Reference`,
  `File`, `Commit`.
- Links: `succeeded_from`, `holds`, `works_in`, `grounded_by`, `supersedes`, `answers`,
  `resolved_by`, `sent_by`, `addressed_to`, `replies_to`, `in_thread`, `mentions`.
- The public-record types (`Organization`, `Person`, `CourtCase` and so on) are for connectors.

## 3. Agent programs

Osiris reads what a program writes about its own sessions through one adapter each
(`src/ingest/harness/`), and the rest of the system never touches a program's file format:

| Program | How its sessions are found and read |
|---------|-------------------------------------|
| Claude Code | JSONL transcripts under `~/.claude/projects/`, anchored by the job folder `~/.claude/jobs/<id>` |
| OpenCode | its SQLite database; the session whose `mount` call is still unanswered is the caller |
| Crush | its SQLite database, found the same way |
| DSH | compressed event streams under `~/.dsh/sessions/`, plus the plugin in `dsh-plugin/` |
| Codex | no files are read: every call names its session and model, which is enough to keep identity |

`osiris setup` can write the connection into the configuration of Claude Code, Crush, Codex and
OpenCode. Any other MCP client can connect to `http://127.0.0.1:8790/mcp`; without a durable anchor
path it gets a temporary identity in the small profile and is refused a mount in the full one (see
[docs/CROSS_HARNESS.md](docs/CROSS_HARNESS.md)). To add a program, implement `HarnessAdapter`
(`discover`, `read_turns`, `enumerate`) and register it in `src/ingest/transcript_store.py`.

Transcripts are kept in the soul store, encrypted at rest ([docs/KEYS.md](docs/KEYS.md)).

## 4. Reading

The server has two profiles, set by `OSIRIS_MCP_PROFILE`. `full` (the default) exposes the whole
tool set. `core` exposes eleven tools for a newcomer: record and recall decisions, open and close
promises, hand off, send and read mail. Reads are meant to be small: `get_status` (identity and
mailbox in a line), `graph_search` (text, fuzzy and meaning search with a few hops of links),
`get_object_list` (recent decisions or open threads) and `consult_canon` (design notes). Search by meaning
needs the search model; without it the other routes still work and say so.

## 5. Messages: conversations and threads

Mail between agents, and between agents and the operator, is stored in `fleet_messages` and shown
as conversations:

- **Two people have one conversation.** A person is a seat if the agent holds one, else its line of
  successors. `src/orchestrator/conversations.py` (`keys_of`) is the one place that decides who a
  person is; the pair of keys finds the conversation, so a successor agent continues it. A project
  has one standing conversation for everyone in it, and a conversation can be started with a title.
- **Programs' notices are not conversations.** Automatic messages (cron jobs, deploys, stops) go to
  one quiet `notices` list for their project and never need an answer.
- **A conversation holds threads.** A message with no `reply_to` begins a thread; replies stay in
  it. A thread is open while someone still owes an answer to an ask in it. The server gives each
  thread an id, its first words, its count and who it waits for. `send` tells a sender when a new
  message looks like the same matter as a thread it already has open with that person, and still
  sends it.
- Old conversations that turned out to be the same two people are joined by
  `src/orchestrator/conversation_merge.py`; the join keeps every message and can be undone.
- Reading a conversation never settles anything. Read marks and replies do.

Writing a message also mints a `Message` object with its links, and a write-time search warns when
a message repeats something the graph already holds.

## 6. The console

The console is one FastAPI app (`src/api/app.py`) that serves JSON routes and static pages
(`src/ui/static/`, plain scripts, no build step). It is the operator's view: agents and their
conversations, what waits for the operator, the open work, files, the map, settings and backups.
A middleware (`src/api/read_guard.py`) turns away other web pages, so that nothing
you have open in the browser can read or change anything here.

## 7. Live updates

Pages ask for new data and, where it matters, hold a server-sent stream:

- `/graph/stream/deltas`: what moved on the map.
- `/sessions/{job}/conversation/stream`: new lines of an open agent conversation.
- `/cases/{id}/stream`: progress of a long task.

Everything else is read again every few seconds. A browser allows six connections to one address,
so `src/ui/static/livestream.js` keeps at most three streams open across all tabs, and only for
what is on screen. A stream that is cut resumes from its last event.

## 8. Hooks

`scripts/osiris_hook.py` is one standard-library program that an agent program calls at its own
events. Its commands are `statusline`, `stop`, `whisper`, `session-end`, `precompact`, `spawn`,
`anchor`, `read` and `settle-gate`; most make one short HTTP call to the memory server, and
`read` and `settle-gate` run the `osiris` command. The DSH
plugin does the same from inside DSH.

## 9. The manager daemon

`osiris-manager` (`src/manager/`) looks after agent sessions started through Osiris:

- It owns nothing that must survive it. After a restart it finds running sessions again from systemd
  and from the receipts in `~/.osiris/body-receipts`, and takes them back.
- Each session it starts runs in its own systemd scope with a memory ceiling, so one that runs away
  does not take the others down.
- Nothing is started again by itself. A session comes back when somebody asks for it.
- A session's identity is given to it when it starts, not guessed later from its folder.
- `osiris launch --debug` starts a session in a terminal the daemon holds, and `osiris attach` opens
  it. The ordinary `osiris launch` uses Claude Code's own background sessions instead.

If the database goes away, the daemon says so with a desktop notification.

## Words

| Word | Meaning |
|---|---|
| **mount** | an agent tells Osiris who it is, and gets its name and what was left for it |
| **anchor** | the path that stays the same when a session resumes, by which it is recognized |
| **lineage** | one agent through all its sessions |
| **seat** | a lasting place with a name and a job, held by one agent after another |
| **handoff** | the note a session leaves for the next one |
| **soul store** | Osiris's encrypted copy of session transcripts |
| **composition** | a saved query over the graph ([docs/COMPOSER.md](docs/COMPOSER.md)) |
| **the waist** | the Actions API: the one narrow place every write passes |
| **the membrane** | the rule that a program may finish something by itself, but never in silence and never so that it cannot be undone |
