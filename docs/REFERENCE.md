<!-- topic: reference -->

# Reference

Tools, settings and routes first, then the full list of record and link types. How it fits together is in
[`../ARCHITECTURE.md`](../ARCHITECTURE.md).

The graph is **objects** (entities) with **assertions** (graded facts) and **links**
(graded typed edges), all append-only in Postgres, with merges recorded as
**object_events** (truth) projected onto `objects.status / merged_into`. The same
`(type, canonical)` pair always resolves to the same object (find-or-create dedup);
merges across separate data sources happen by normalized name, by shared LEI
(deterministic), or through review-gated probabilistic entity resolution. A `Person`
object is never merged automatically.

## Evidence classes

Confidence is a **projection of how a fact was obtained**, not a parser's guess.

| Class | Base confidence | Meaning |
|-------|----------------|---------|
| `SELF_DECLARED` | 0.90 | the entity says so (rel=me, profile field, own commit email) |
| `AUTHORITATIVE_API` | 0.85 | an authoritative dataset/registry asserts it |
| `CORROBORATED` | 0.80 | **read-time only**: at least 2 independent sources agree |
| `DIRECT_OBSERVATION` | 0.60 | observed to exist (a fetched page, an on-chain tx) |
| `DERIVED` | 0.40 | inferred (handle from email local-part, format variant) |
| `CO_OCCURRENCE` | 0.35 | seen near the subject (mined from a snippet) |

`CORROBORATED` is computed at read time (storing it would go stale). The frontier and
the subject-report read tiers off these classes.

## Sources & capabilities (`src/orchestrator/sources.py`, the playbook as data)

`suggest(object_type)` returns the capabilities worth running on an object; the `suggest_sources` tool
shows them.

### Collect (federate a base)

| id | applies to | keyless | yields |
|----|-----------|:------:|--------|
| `wikidata` | Organization, Person | ✅ | founders/officers, official social accounts, relationship network |
| `edgar_formd` | Organization | ✅ | private financing rounds: officers, amounts, investor counts, feeder SPVs |
| `edgar_expand` | Person, Organization | ✅ | every filing mentioning an operator, giving their co-investment book |
| `gleif` | Organization | ✅ | LEI (deterministic global key) + jurisdiction + ownership parents |
| `bc_registry` | Organization | ✅ | BC registration #, CRA business #, type/status/jurisdiction (+ the family) |
| `litigation` | Organization, Person | ✅ | lawsuits & enforcement: dockets, parties, judges |
| `clinicaltrials` | Organization | ✅ | registered human trials: status, sites, investigators |
| `facility_cotenants` | Organization | ✅ | the other sponsors running trials at a clinical site |
| `footprint` | Username, Email, Account, Person, Domain, URL | ✅ | GitHub/social/web identifiers via the cascade |
| `etherscan` | CryptoAddress | ⚠️ keyed | an EVM address's top counterparties, balance, token flow, contract identity |

### Load a whole list by hand

These are run from a terminal by whoever wants the list; nothing starts them. What they load is
read by the screens in the next table, by the dossier and by the address lens.

  * `uv run python -m src.ingest.opensanctions <url or file.ftm.json>`: the OpenSanctions
    sanctions and PEP list (licence in `../RESPONSIBLE_USE.md`).
  * `uv run python -m src.ingest.edgar`: the SEC list of registered companies, keyed by CIK.
  * `uv run python -m src.ontology.ingest_cli [enterprise|mobile|ics]`: the MITRE ATT&CK bundle.

### Analyze (read-model lenses)

| id | applies to | yields |
|----|-----------|--------|
| `dossier` | Organization, Person | identity properties + the named relationship network |
| `discrepancy` | Organization | operational geography the disclosed home omits |
| `coinvestment` | Organization | other companies funded by SPVs sharing a (non-platform) operator |
| `subject_report` | Person, Account, Username, Email | who is this? Verified / Corroborated / Speculative tiers |
| `sanctions_screen` | Person, Organization | name/identifier matches vs the ingested sanctions/PEP base |
| `sanctioned_wallet` | CryptoAddress | is this address or any counterparty an OFAC-listed wallet? + holder |
| `network_screen` | Organization, Person | is anyone in this entity's financing network on a watchlist? |

Data-source licenses (notably OpenSanctions **CC-BY-NC**) are in
[`../RESPONSIBLE_USE.md`](../RESPONSIBLE_USE.md).

## MCP tools

`src/mcp_server.py` is the AI surface. Its own `tools/list` call is always in sync with
the code, so use that (or the console) for the full list. The tools fall into these groups:

| Group | Examples | Does |
|-------|----------|------|
| Orient | `mount`, `orient`, `get_status`, `suggest_sources` | register a session, read where things stand, get the playbook for an object |
| Read the graph | `search`, `graph_search`, `recall`, `dossier`, `object_events`, `list_assertions` | find objects and read their facts, history and the named relationship network |
| Write records | `record_decision`, `open_thread`, `thread`, `amend_decision`, `settle` | write down decisions and open work, and close a session cleanly |
| Coordinate | `send`, `inbox`, `get_mail`, `wake`, `launch`, `resume`, `roster`, `team` | mail between agents, start and wake sessions, see who is working |
| Hygiene | `consolidate`, `merge`, `unmerge`, `retire`, `retire_object`, `backfill`, `graph_lint` | re-type (`consolidate`, the operator only) and merge duplicates, retire records, repair, check the graph |
| Seats and projects | `seat`, `project`, `agent` | create and manage roles, projects and sessions |
| Saved views and lessons | `composition`, `practices`, `practice`, `consult_canon` | run saved queries, find and record techniques, read design notes |
| Settings | `settings`, `backup_settings` | read and change the settings registry and backup settings |

Each tool that takes an object accepts a UUID or a name. Run the server with
`python -m src.mcp_server`: it speaks stdio by default, and with
`OSIRIS_MCP_TRANSPORT=streamable-http` it runs as one shared server on the configured
host and port.

See [`../samples/`](../samples/) for real `dossier_report` and evidence outputs.

## The narrow waist (`src/actions/core.py`)

Every driver emits only through these; the kernel imports no driver.

```
create_or_find_object(type_, canonical, actor, case_id?, hop_distance?) -> uuid
assert_property(object_id, name, value, source_id, observed_at, confidence, *, evidence_class?, ...) -> int
create_link(from_id, to_id, type_, source_id, observed_at, confidence, *, properties?, evidence_class?, ...) -> int
merge_objects(winner_id, loser_id, justification, actor) -> None
set_status(object_id, status, justification, actor) -> None
```

All calls are idempotent (find-or-create on canonical); background work claims work items
via an atomic partial-unique index on `helper_runs`; mutations flow to a durable `outbox`.

## The console's Settings pane

Open it from the search box (`Ctrl+K`, then *Settings*), the gear in the rail, or the
Settings button in the bar at the foot. One pane with a menu on the left. Each section is
loaded on its own, so one failing never blanks the others.

| Section | Shows |
|---------|-------|
| **Appearance** | light, dark or the device's own (the size of the bar at the foot is chosen in the bar's Status sheet) |
| **This computer** | the running version and whether an update is ready but not running; the set-up checklist (what is done and what is not, with the reason); where chats condense, for each model |
| **Agents and mail** | when mail may wake an agent, and how often |
| **Background jobs** | what Osiris does by itself on a schedule |
| **Filing suggestions** | how many suggestions you are asked to judge |
| **Keeping copies** | how much is kept, when copies are made, when you are warned (the copies themselves are on the Backups page) |
| **Map** | how the map is laid out |
| **Outside services** | keys for services Osiris reads from |
| **Programs of Osiris** | memory, connections and addresses of Osiris's own programs |
| **Troubleshooting** | measuring tools; they slow Osiris down while on |

An install with no agents hides the groups that have nothing to act on. Every setting has
a plain name and a help line (from `src/config/settings_words.py`; a test fails if a
registered setting has no words). A typed change is saved with its own button; an ordinary
switch saves at once. A setting marked risky, or one that holds a secret, asks "Why are you changing this?" and
keeps the answer with the change. A secret is never shown; the field says only whether it
is set.

The checklist in This computer is read-only: ✓ is done, ○ is not done yet, ! needs attention. It covers
the encryption key and its recovery, service restarts, encryption of older data, the backup password
and targets, old write-ahead log, trusted folders, captured seats and the restore test. Steps this
install cannot do are left out. The running version is shown above it.
A repair offered there is first run as a dry run, and applied only after you confirm.

### Console routes

Paths of the console's own web application, which listens on the local machine only. Agents reach
settings, backup settings and repairs through the tools `settings`, `backup_settings` and `backfill`,
which check who may change what. The key routes have no tool.

| Route | Method | Does |
|-------|--------|------|
| `/settings` | GET / POST | GET: every setting with its words, value, groups and repairs. POST `{key, value, because?}`: change one |
| `/backfill` | POST | `{target, dry_run, because?}`: a repair, dry run first |
| `/deploy-status` | GET | `{running_sha, deploy_snapshot_sha, in_sync}` |
| `/readiness` | GET | the set-up checklist |
| `/backup-settings` | GET / POST | backup configuration, see [`BACKUP.md`](BACKUP.md) |
| `/offload-runner/tick` | POST | one offload attempt now, same as `osiris offload-runner tick` |
| `/soul-key/status`, `/restic-key/status` | GET | key facts, never key bytes or the password |
| `/soul-key/init`, `/soul-key/rotate`, `/soul-key/restore-drill`, `/restic-key/init` | POST | mint, rotate, drill, mint (the Backups page's buttons) |
| `/soul-key/recovery-material`, `.../complete`, `/soul-key/recovery-blob`, `/soul-key/recover-from-browser` | POST / GET | enroll and recover with a security key from the browser, see [`KEYS.md`](KEYS.md) |
| `/soul-key/envelope/*`, `/soul-key/at-home`, `/soul-key/encrypt-existing`, `/at-home/*` | GET / POST | recipients of the key, the plaintext copy, the restore test, the NAS pairing: the Backups page |
| `/merge-candidates` | GET | pairs that look like one thing |
| `/merge-candidates/{id}/resolve` | POST | judge one pair |

## Repo map

```
src/
  actions/        the kernel: event-sourced Actions API (the narrow waist)
  ontology/       the schema catalog, canonicalize, entity_type (Person/Org), resolution
  parsers/        evidence taxonomy and per-source parsers
  ingest/         the federators (one module per open base) and their CLIs
  orchestrator/   sources (the playbook), cascade, router, ratelimit, budgets, dossier,
                  discrepancy, coinvest, enrich, monitor, watchers, compose, satellite,
                  and the console's server-side logic
  dissemination/  dossier_report (the Markdown deliverable), brief (PDF)
  connectors/     network seams (http clients, store, browser and leases [experimental])
  api/            FastAPI app (the console's server)
  ui/static/      the console's pages (plain JavaScript and CSS)
  workers/        Arq worker: enqueued jobs and crons, fault-isolated from the API
  manager/        the session manager (daemon, client, attach)
  config/         settings and the settings registry
  db/             connection pools, Redis, locks
  mcp_server.py   the MCP server (the AI surface)
  cli.py          the osiris command line
  lab/            offline frontier-policy research [experimental]
alembic/          migrations
helpers/          footprint helper manifests (YAML)
deploy/           systemd units, compose files and scripts; see DEPLOY.md
tests/            pytest-asyncio and testcontainers (real Postgres and Redis)
samples/          real generated dossiers and evidence exports
```

<!-- osiris:compiled:begin v=schema-v1 -->
## Data model

From `src/ontology/schema.py`, the single source of truth. `python -m src.ontology.schema` prints the
current list.

### Entity object types

| Type | Canonical schemes | Description |
|------|-------------------|-------------|
| `Organization` | `cik:` · `lei:` · `bc-reg:` · `Q` · `sec-org:` · `company:` · `ctgov-org:` | A company, fund, agency, or other organization. |
| `Person` | `sec-person:` · `ctgov-person:` · `Q` · `subject:` · `cluster:` · `person:` · `dev:` | An individual: officer, director, investigator, developer, or identity hub (resolved probabilistically; never merged automatically). |

### Asset object types

| Type | Canonical schemes | Description |
|------|-------------------|-------------|
| `CryptoAddress` | `eth:` · `wallet:` | An on-chain wallet/address (EVM, fused with OFAC designations). |
| `Property` | `harris-notice:` | A real-property parcel / foreclosure notice. |

### Record object types

| Type | Canonical schemes | Description |
|------|-------------------|-------------|
| `CourtCase` | `courtlistener:` | A litigation docket / opinion (parties, court, judge). |
| `ClinicalTrial` | `nct:` | A registered human trial (status, sites, investigators). |
| `ObservedData` | `ioc:` · `threatfox:` | Raw evidence: a scraped record or feed entry behind a claim. |

### Identity object types

| Type | Canonical schemes | Description |
|------|-------------------|-------------|
| `Account` | `github:` · `twitter:` · `linkedin:` · `instagram:` · `youtube:` · `facebook:` · `soundcloud:` · `replit:` · `gitlab:` · `pypi:` | A platform account (github:, twitter:, etc.): a footprint fragment. |
| `Username` | n/a | A handle: connective tissue across platforms. |
| `Email` | n/a | An email-address observable. |
| `Phone` | n/a | A phone-number observable (enriched offline). |

### Web object types

| Type | Canonical schemes | Description |
|------|-------------------|-------------|
| `URL` | `http` · `https` | A web page / search hit / archived snapshot. |
| `Domain` | `about.me` | A DNS domain observable. |

### ThreatIntel object types

| Type | Canonical schemes | Description |
|------|-------------------|-------------|
| `IntrusionSet` | n/a | An actor cluster: tracked related intrusion activity. |
| `ThreatActor` | n/a | The human or group behind activity. |
| `Campaign` | n/a | Time-bounded activity attributed to an actor. |
| `Malware` | n/a | Malicious software: a capability an actor uses. |
| `Tool` | n/a | Legitimate/utility software used in operations. |
| `AttackPattern` | n/a | A technique (MITRE ATT&CK Txxxx): how something is done. |
| `Indicator` | n/a | An IOC / detection signal: a hash, IP, or domain. |
| `CourseOfAction` | n/a | A mitigation / response to a technique (ATT&CK course-of-action). |
| `Tactic` | n/a | An ATT&CK tactic: the adversary's goal a technique serves. |
| `Identity` | n/a | A STIX identity: the named individual/org/sector behind activity. |

### Software object types

| Type | Canonical schemes | Description |
|------|-------------------|-------------|
| `SoftwareProject` | `repo:` | A software repository / project. |
| `Commit` | `commit:` | A version-control commit: an event in a project's history. |
| `Thread` | `thread:` | An open thread, wall item, or next step: project memory of what's unresolved. |
| `Reference` | `ref:` | A design/reference document: external canon or this project's own docs, ingested as project memory. |
| `Decision` | `decision:` | An architectural/design decision mined from a project's own commit rationale: the reasoning behind a change, kept as queryable institutional memory. |
| `File` | `file:` | A tracked file in a repository (metadata only; content stays in git and is read on demand). Its `role` lets similar files be compared across repos. |
| `Agent` | `agent:` | An AI agent session operating over the graph, working in a project on behalf of a principal. Carries its source model as provenance. |
| `Tension` | `tension:` | A held polarity: two positions in productive tension, neither one settled. Unlike a Decision (which settles something) or a Thread (which closes), a Tension stays open: its current lean is recorded but never auto-resolved, and its history of leaning one way or another over time is kept. |
| `BlindSpot` | `blindspot:` | A project's registered blind spot: something its own test/verification setup cannot check from where it runs, and a note on where real verification actually happens (one recorded case: hundreds of headless-browser tests passed while every mobile device was actually broken). Held like a Tension, as a stable per-project fact that's never resolved away, and surfaced at `orient()` so a session knows the limits of its own test coverage before trusting a passing test run. |
| `Superstition` | `superstition:` | A dead workaround: a practice that a since-fixed bug once justified, explicitly retired by name once the underlying fix landed. The lesson behind a workaround often outlives the bug that caused it, so `record_decision(obsoletes=[...])` retires these explicitly, and `orient()` announces recent retirements project-wide so anyone still following the old workaround is told to stop. |
| `Practice` | `practice:` | A transferable technique: the positive counterpart to a Superstition, closing a gap where lessons learned in one place were not reaching anyone else (one case: the same install step gotcha was independently rediscovered by two separate teams in the same hour because nothing durable held the lesson, only markdown files nobody else's search reached). Shape: `statement` (one imperative line), `failure_prevented` (the concrete symptom, findable mid-failure), and `surface` (matching a BlindSpot's domain vocabulary). A Practice is timeless, not tied to a moment: unlike a Decision ("we chose X here, at this time"), a Practice is true regardless of repo or date. Its `confirmed` count is derived from `witnesses` links at read time, never stored as an incrementing counter, to avoid a read-then-write race under concurrent updates. A refuted Practice converts to a Superstition (`record_decision(refutes=...)`), but the original Practice stays active and carries a `refuted_by` flag rather than being retired outright, so a half-remembered but now-refuted lesson stays findable, with the flag attached. |
| `Reflection` | `reflection:` | A memory kept for its own sake: open-ended or reflective conversation, kept as exactly what it is, remembered and queryable but never treated as actionable. No work surface (briefing, wall, backlog, duty extraction) may present it as a task, and nothing resolves or closes it, because there is nothing to resolve. |
| `Message` | `message:` | A piece of inter-agent mail or a direct message, graphed as the postal layer between agents. Messages carry `sent_by`/`addressed_to`/`broadcast_to`/`replies_to` edges and can `mentions` decisions, threads, or agents for context that's traversable in the graph. Written once and never mutated, only read and acknowledged. The underlying message-delivery table is the operational record; the Message object is what makes mail traversable as part of the graph. |
| `Seat` | `seat:` | A durable role within a project or team: the fleet's addressable identity. Minted exactly once as `seat:<uuid8>` and never re-keyed: its handle, its project/team, and its working-directory anchor are all mutable assertions layered on top of it, because the underlying bug class this fixes was keying identity on mutable facts like path or session id. Individual agent sessions hold a Seat in succession via `holds`; the Seat outlives all of them, and exists before its first session ever starts, which is what lets the manager daemon export its identity at process start. |
| `Worktree` | `worktree:` | A second checkout of a project. |
| `Proposal` | `proposal:` | A program's guess, waiting to be judged. |
| `SystemSource` | `system:` | An automatic write with no agent behind it. |
| `MachineIdentity` | `machine:` | A CI bot or another committer that is not a person. |
| `Artifact` | `artifact:` | A build, a deploy or a document. |
| `Evaluation` | `evaluation:` | A test or review verdict. |
| `Postponement` | `postponement:` | Something the operator put off. |

### Observable object types

| Type | Canonical schemes | Description |
|------|-------------------|-------------|
| `IPv4` | n/a | An IPv4 address observable. |
| `TelegramChannel` | n/a | A Telegram channel observable. |
| `FileHash` | n/a | A file hash observable (md5/sha1/sha256). |
| `Phrase` | n/a | Free text: a search seed. |

### Link types

| Link | Connects | Meaning |
|------|----------|---------|
| `controlled_by` | CryptoAddress → Person/Organization | Asset/wallet is controlled by a holder. |
| `owns` | Person/Organization → * | Owns the target. |
| `owned_by` | n/a | Is owned by the target. |
| `subsidiary_of` | Organization → Organization | Is a subsidiary of the target org. |
| `ultimate_parent` | Organization → Organization | Ultimate parent org (GLEIF level-2). |
| `founded_by` | Organization → Person | Founded by the target person. |
| `officer` | Organization → Person | Has the target as an officer. |
| `director` | Organization → Person | Has the target as a director. |
| `ceo` | Organization → Person | Has the target as CEO. |
| `chairperson` | Organization → Person | Has the target as chairperson. |
| `directs` | Person → Organization | Person directs the target org. |
| `promoter` | n/a | Promoter of the target. |
| `represents` | n/a | Legal/agent representation. |
| `associate_of` | Person → Person | Known associate. |
| `member_of` | Person → Organization | Membership in an organization. |
| `employs` | Organization → Person | Employment relationship. |
| `not_same_as` | n/a | Negative entity-resolution memory: confirmed distinct, suppresses re-matching. |
| `family` | Person → Person | Familial relationship. |
| `sponsors` | Organization → ClinicalTrial | Sponsors the target (trial/event). |
| `investigator` | ClinicalTrial → Person | Investigator on the target trial. |
| `site` | ClinicalTrial → Organization | Trial site / facility. |
| `raises_for` | Organization → Organization | Feeder SPV raises capital for the core company. |
| `transacted_with` | CryptoAddress → CryptoAddress | On-chain counterparty (aggregated flow). |
| `litigation` | Organization/Person → CourtCase | Party/mention in a court case. |
| `appears_in` | n/a | Subject appears in the target record. |
| `has_account` | Person → Account | Identity hub has the target account. |
| `has_email` | Person → Email | Has the target email. |
| `has_url` | * → URL | Has/owns the target URL. |
| `has_domain` | * → Domain | Has/owns the target domain. |
| `has_subdomain` | Domain → Domain | Subdomain of. |
| `is_profile` | Account → * | Account is a profile of the subject. |
| `declares` | n/a | Self-declared social/owned link (rel=me, profile). |
| `committed_as` | * → Email | Commit-authored as the target email. |
| `derived_handle` | n/a | Handle derived from a local-part (speculative). |
| `co_occurs` | n/a | Co-occurs near the subject in a snippet (speculative). |
| `rel_me` | Account/Person → Account/URL | Self-declared identity link (rel=me / profile). |
| `spouse` | Person → Person | Spouse. |
| `registered_with` | n/a | Registered with the target authority/registry. |
| `related_to` | n/a | Generic association: the specific kind (for example, an AI-extracted relationship) is kept in the link's `relation` property. |
| `search_variant` | n/a | A search/handle variant. |
| `linked_to` | n/a | Generic association. |
| `has_observation` | * → ObservedData | Points at raw observed evidence. |
| `acts_for` | Agent → Person | Agent acts on behalf of the principal (authority). |
| `works_in` | Agent → SoftwareProject | Agent operates in the target project. |
| `spawned_by` | Agent → Agent | A sub-agent was spawned by (delegated from) its direct parent agent: the delegation tree, distinct from `acts_for` (authority). |
| `sent_by` | Message → Agent | Message was sent by an agent (provenance). |
| `addressed_to` | Message → Agent | Direct message was addressed to this specific agent. |
| `broadcast_to` | Message → SoftwareProject | Message was broadcast to a project channel. |
| `replies_to` | Message → Message | Message replies to an earlier message (reply chain). |
| `in_thread` | Message → Thread | Message belongs to a persistent work thread. |
| `succeeded_from` | Agent → Agent | A newly minted successor session → the session it succeeded: when a session picks up after a model swap or a fresh context, it gets its own lineage-linked id rather than continuing to write under the old session's name. Distinct from `spawned_by` (delegation), this edge is about succession. |
| `forked_from` | SoftwareProject → SoftwareProject | Successor project → its ancestor project: the declared shape for treating a new, independent sibling project as a fork rather than a merge. Two objects, each keeping its full independent history, connected by one edge instead of being collapsed into one. Mirrors `succeeded_from`'s successor-to-predecessor direction at the Agent level, but moves no data the way a merge does: `in_repo`/`works_in`/`governs` edges on both sides stay exactly where they were. Minted only by an explicit fork action, never inferred from evidence alone. |
| `succeeds_seat` | Agent → Agent | Holder → the agent session that held this Seat immediately before it. Distinct from `succeeded_from`, which tracks succession of the same conversation/lineage across a model swap: this instead tracks a different conversation taking over the same role in the same project, so a Seat's holder history is walkable from the graph record. (This edge was added after a real incident where its absence let one session mistake a live, separately-running session for its own past self and ask to be merged with it.) |
| `governs` | Seat/Person → SoftwareProject | The charter: the repositories a Seat is responsible for. A Seat's scope of responsibility follows the Seat, not the working directory it happens to be running in. Distinct from `works_in` (an individual session's current working location): `governs` is an explicit, self-declared charter that survives both a folder move and a handoff to a successor, since it lives on the Seat rather than accumulating per-session. Healed by a compensating event (`valid_until`) when a repo drops off the charter, never deleted, so a Seat's shrinking scope stays a fact the graph remembers. |
| `holds` | Agent → Seat | The binding: the agent session currently holding a durable Seat. Minted at attach time (via the one-time token the spawning process exported at birth), re-linked to a successor at every handoff so the binding follows the active lineage; the old link is healed via `valid_until`, never deleted, so a Seat's holder history stays walkable. Distinct from `succeeds_seat` (holder → prior holder, session-to-session): `holds` is session → role. |
| `archived_snapshot` | * → URL | A Wayback/archive snapshot of the target. |
| `same_as` | n/a | Identity merge edge (loser → winner). |
| `uses` | n/a | Actor/source employs this capability or technique. |
| `indicates` | Indicator → * | Indicator points at the linked malware/technique. |
| `based-on` | Indicator → * | Indicator derived from raw observed evidence. |
| `subtechnique-of` | AttackPattern → AttackPattern | A more specific technique under a broader one. |
| `authored_by` | Commit → Person | Commit authored by a developer. |
| `in_repo` | Commit/File/Decision/Thread/Tension/Reflection/BlindSpot/Superstition/Practice → SoftwareProject | Belongs to a repository: commits and files from the git ingest, plus captured session items (decisions, threads, tensions, reflections, blind spots, superstitions, practices) filed to their project. |
| `follows` | Commit → Commit | Commit follows its parent (the history DAG). |
| `noted_in` | Thread → Commit | A thread / wall item surfaced in this commit's rationale. |
| `resolved_by` | Thread → Commit/Decision | The artifact that addressed this thread (closes it): either a later commit found automatically, or the commit/decision a session names explicitly when resolving the thread. This is the strong closure link, backed by a named artifact. |
| `closed_by` | Thread → Agent/Person/SystemSource | Who closed this thread. Written every time a thread is closed, also when no artifact is named (`resolved_by` names what closed it). |
| `cites` | Reference/Decision/Thread/Evaluation → Reference/Decision/Thread/Practice/Superstition/Agent | This document cites, or draws from, that reference, or a Decision/Thread's own prose named another object by id in its text. This is a weaker, general claim than `answers` (which specifically means a Decision settling a Thread): `cites` just means an author's own text points at another object. A `self_referential` flag on the link marks an author citing their own earlier work, kept separate from genuine cross-author structure. |
| `informs` | Reference → SoftwareProject/Commit | This reference grounds / informs that artifact. |
| `mentions` | Reference/Commit/Message → Organization/Person/Decision/Thread/Agent | This object names/references that entity: an organization, person, decision, thread, or agent mentioned in text. For messages, this is what makes inter-agent conversation traversable: a message can be linked directly to the Decision or Thread it discusses. |
| `decided_in` | Decision → Commit | Decision was stated in this commit (the reasoning behind it, sourced). |
| `supersedes` | Decision → Decision | This decision replaces an earlier one. The working record is the property pair `supersedes` / `superseded_by` on the decisions, written by `record_decision(supersedes=...)`; a graph migration can also add the link. |
| `grounded_by` | Decision → Reference | Decision is grounded by this design reference. |
| `answers` | Decision → Thread | This decision is the answer to that thread: the ruling a question was raised to get. Distinct from `decided_in` (where it was said) and `grounded_by` (what it rests on), `answers` names what the decision actually settled. Minted by `record_decision(resolves=...)`, which closes the thread in the same action, so a decision that names its own question never leaves that question open. |
| `witnesses` | Practice → Decision/Commit/Thread | This Decision/Commit/Thread is evidence for the Practice: one witness is a hunch, several is a confirmed pattern. Minted explicitly by `record_decision(confirms=...)` or `record_practice(witnesses=...)`, never auto-linked from a mere topical search match, the same discipline followed by `grounded_by`/`obsoletes`/`supersedes`. The `confirmed` count on a Practice is this link's count, read at query time. |
| `implements` | Decision → Decision | This Decision is a specific execution of that standing, more general decision; unlike `supersedes`, the parent decision stays in force. This captures a relationship that's neither "supersedes" nor "cites": a specific application of a general standing rule. Same general-to-specific family as `witnesses`. |
| `rediscovers` | Decision → Decision | This later Decision independently arrived at a finding an earlier one already recorded, without anyone noticing the earlier one first. Points from the later finding to the earlier one. It buries neither side (unlike `supersedes`), and unlike `implements`, the later decision doesn't execute the earlier one's plan, it re-derives the same conclusion independently. Minted by `record_decision(rediscovers=...)`. |
| `narrows` | Decision → Decision | This later Decision bounds the scope of an earlier one without refuting or superseding it: the earlier decision's own conclusion stays correct within its now-more-visible limit. Non-destructive by construction, with no property write and no status change on either side, unlike `supersedes`. Minted by `record_decision(narrows=...)`; surfaced on the bounded decision via `recall()`'s `narrowed_by` field. |
| `managed_by` | Seat → Seat | The org chart: a worker Seat's manager of record, either the Seat that minted it or the Seat it was adopted under. This is the first Seat-to-Seat link type, distinct from `holds` (session → role) and `governs` (Seat → the repos it's responsible for): this one is role → role, the reporting structure that coordinator Seats extend themselves with. Never healed by `valid_until` on a mere reassignment request; the minting function only ever adds a missing edge, never removes one, since restructuring the org chart is treated as a deliberate, explicit action rather than an automatic side effect. |
| `peer_of` | Seat → Seat | A symmetric Seat-to-Seat partnership: recognition-first, making a pair legible to mail routing, review assignment, and succession. This catalog has no `symmetric` flag: the link is stored as a single directional row (in whichever order the caller named the pair), and every reader has to query both the from-id and the to-id side, the same pattern used elsewhere for a symmetric relationship stored on a directional column. Version 1 supports pairs only, no chains: the peer-linking function refuses if either side already carries an active `peer_of` edge. |
| `admitted_by` | Thread → Agent | Who let this thread in. |
| `authorized_by` | Agent → Decision/Thread | What gave this agent its authority. |
| `committed_by` | Commit → Agent | The agent that made the commit. |
| `committer_for` | MachineIdentity → SoftwareProject | A bot that commits to this project. |
| `derived_from` | Artifact → Artifact/Reference/Commit | What this output was made from. |
| `evaluated_by` | Agent/Artifact → Evaluation | A test or review verdict on the target. |
| `killed_by` | Superstition → Commit/Decision | What proved a wrong belief wrong. |
| `possible_upstream` | Decision/Thread/SoftwareProject → Message/Decision/Thread/Reference/Agent/URL | A likely origin, not proven. |
| `produced` | Agent → Artifact/Commit/Decision/Thread | What the agent made. |
| `recorded_by` | Decision/Thread → Agent | Who wrote it down. |
| `refuted_by` | Practice → Commit/Decision | Evidence against a practice. |
| `revises` | Artifact → Artifact | A newer version of an output. |
| `ruled_by` | Decision → Person | The person whose ruling this is. |
| `vendor_of` | SoftwareProject → Reference | The vendor's own reference for a project. |
| `worktree_of` | Worktree → SoftwareProject | A second checkout belongs to this project. |
<!-- osiris:compiled:end -->
