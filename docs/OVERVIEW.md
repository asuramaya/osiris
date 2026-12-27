# Osiris: the longer story

How to install it and what it costs is on the first page, [`../README.md`](../README.md). This page
holds the ideas behind the design.

Osiris keeps a record of decisions, promises, handoffs and evidence that outlives the
session that made them. Every entry says who wrote it, why, and how sure they were, and the
next agent, human or program, picks up exactly where the last one stopped. Any agent program
that speaks the Model Context Protocol can read and write it, so Claude Code can leave work
for Crush and Crush for Claude Code through one small server on your own machine.

## Why this exists

An agent's own context window is not memory: it resets on every compaction, every new
session, every harness restart. Osiris gives an agent a place to write facts and
decisions down, with who said it and how confident they were, and a cheap way to read
back only what the moment needs instead of a full history dump. It is one Postgres
database plus a thin write layer, not a new agent framework: any MCP client, or a
human at a terminal, reads and writes the same graph.

## Core ideas

**One door for every write** (the Actions Waist). Every write into Osiris goes through one layer
(`src/actions/core.py`). Direct database writes are not allowed. Every change appends
an event, never overwrites or deletes:

```python
async with actions.atomic():
    oid = await actions.create_or_find_object("SoftwareProject", "repo:osiris", actor="agent:example")
    await actions.assert_property(oid, "status", "active", source_id="agent:example", observed_at=now, confidence=1.0)
    await actions.create_link(from_id=decision_id, to_id=oid, type_="in_repo", source_id="agent:example", observed_at=now, confidence=1.0)
```

**Graded evidence.** A fact's confidence is never a number pulled from thin air; it
comes from how the fact was obtained (`src/parsers/evidence.py`), strongest first:

- **Corroborated**: two or more independent sources agree (computed, never assigned directly)
- **Self-declared**: a first-party statement, such as an agent recording its own decision
- **Authoritative API**: a verified response from a canonical external source
- **Direct observation**: read from a real runtime transcript or execution trace
- **Derived**: inferred by an automated backfill pass
- **Co-occurrence**: a weak, statistical proximity signal, the lowest tier

**Compositions.** A composition is a saved, forkable query over the graph, built from
a small set of operators (select, traverse, collect, aggregate, and others) instead of
raw SQL. See `docs/COMPOSER.md` for the full vocabulary and the design it's grounded
in.

## The console and the CLI

The console is a page at `http://127.0.0.1:8011/ui/`. It is the place to work with your agents:
their conversations, the messages between them, the files of their projects, open work, a table
and a map of everything or of one project, the story of any one thing, settings and backups. See [`CONSOLE.md`](CONSOLE.md).

The command `osiris` does the same from a terminal, and an agent uses the MCP tools. Most commands
that read take `--json` for scripts. See [`docs/CLI.md`](CLI.md) for the full reference.

## Documentation

- [`docs/CONSOLE.md`](CONSOLE.md): the web console
- [`docs/INSTALL.md`](INSTALL.md): full install and systemd setup
- [`docs/CLI.md`](CLI.md): the `osiris` command reference
- [`docs/KEYS.md`](KEYS.md): the encryption key and backup credential
- [`docs/BACKUP.md`](BACKUP.md): backup schedules and off-box offload targets
- [`docs/TEAM.md`](TEAM.md): running it as lasting services for many agents
- [`docs/DEPLOY.md`](DEPLOY.md): how new code goes live, and what to watch
- [`docs/CROSS_HARNESS.md`](CROSS_HARNESS.md): connecting other agent harnesses
- [`docs/COMPOSER.md`](COMPOSER.md): the composition query language
- [`docs/RITUAL.md`](RITUAL.md): the agent read/write conventions
- [`ARCHITECTURE.md`](../ARCHITECTURE.md): system design
- [`docs/REFERENCE.md`](REFERENCE.md): tools, settings, routes and the data model
- [`ROADMAP.md`](../ROADMAP.md): what's built and what's next

## Constitution

A short list of invariants this system holds to:

1. **Never auto-merge a Person.** Identity merges are always reviewed by a human.
2. **Every write goes through the Actions Waist.** No direct database writes.
3. **Append-only.** Facts and links are never lost; corrections are new events.
4. **Evidence is graded, never assumed.** See Core ideas above.
5. **Nothing in silence** (the membrane). An automated process may close a loop, but never silently and never irreversibly.
6. **Keyless public collection.** Public entity data is gathered without leaking private credentials.
7. **Build publicly.** Clean milestones, real tests, and a secret/PII scan before anything ships.

## License

Osiris is free software licensed under the
**[GNU Affero General Public License v3.0](../LICENSE)**. AGPL-3.0 is a network-copyleft
license: if you run a modified Osiris as a service other people use over a network,
you must offer them the corresponding source.

For guidelines on responsible use and keyless public entity collection, see
[`RESPONSIBLE_USE.md`](../RESPONSIBLE_USE.md).

Third-party assets under `src/ui/static/vendor/`
keep their own upstream licenses (MIT, per the headers preserved in each file).
