<!-- topic: ritual -->

# How an agent works with Osiris

A session ends when its context is compacted, when it crashes, or when somebody closes it. What was
only in its context is gone then. What was written to Osiris is there for the next one. So an agent
does five things:

1. **Mount.** Say who it is: `mount(cwd=..., job_dir=...)`. It then gets its own name, its seat and
   what earlier sessions left.
2. **Look.** Read what waits: `get_status()` and `get_mail()`, or `orient(cwd=...)` for the whole
   picture.
3. **Ask before deciding.** Look for what was settled before: `search(query)` or `recall(ref)`.
4. **Write as it goes.** Record a decision or a promise the moment it is made.
5. **Settle.** Before the context ends, write down what is not written yet.

A small install (`osiris setup`) offers a short list of tools: `mount`, `orient`, `record_decision`,
`open_thread`, `thread`, `recall`, `search`, `acknowledge`, `send`, `inbox` and `settle`. The others
named on this page come with the full list.

## Writing as you go

**`record_decision`**, when something is decided or turned down:

- `rationale` says why; `kind` is `ruling`, `reset`, `override`, `rejection` or `choice`.
  A ruling is what the person said; left out, it is a `choice`.
- `grounds=["ref:<slug>"]` names what it rests on.
- `supersedes="decision:<id>"` replaces an older decision, which stays readable.
- `resolves=["thread:<id>"]` closes the questions it answers.
- The answer lists earlier decisions that look related.

**`open_thread`**, when something is left to do or to ask:

- `kind="obligation"`: a promise somebody owes. It needs a mounted caller.
- `kind="task"`: ordinary work.
- `kind="question"`: something a person or another agent must answer.
- `owner` is `"operator"` (the person) or a seat. An obligation without an owner goes to the caller's
  own seat; the other kinds may have none.

**`thread(ref, action="resolve")`**, when it is done. `artifact` names the proof: a commit
(`commit:<hash>`), a decision (`decision:<id>`) or a place in a file.

## Reading without filling the context

- **`get_status()`**: who you are, how much mail waits, how the others stand. A few lines.
- **`search(query)`**: finds records by words and by meaning. **`graph_search(query, project?, lineage?,
  max_depth?)`** also returns records linked within `max_depth` steps (0 unless you say otherwise).
- **`threads()`**: your open threads. **`get_object_list(object_type, project)`** pages through a
  project's recent threads or decisions.
- **`recall(ref)`**: one record in full.
- **`consult_canon(query)`**: the shared reference library.

## Settling

`settle()` without arguments only looks: it lists promises still open, whether a handoff exists and,
with `repo_path`, uncommitted changes. Then
`settle(decisions=[...], threads_open=[...], threads_resolve=[...])` writes each item. One that fails
comes back in `rejected`, and the others are still written. The session is ready to end when the answer
says `complete: true`.

**The handoff.** Put `is_handoff: true` on the decision that says how things stand. The next session is
shown it first, in full, and picks it up with `ack_handoff(ref=...)` (`acknowledge` in a small install).

## Several agents in one project

1. Look at the open threads first, so that two agents do not work on the same files.
2. Say so before a wide change: `send(to="<project>", body="...")`.
3. Commit only the files you changed, never everything at once.
