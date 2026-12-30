# Osiris

**A shared memory for your coding agents, on your own computer.**

If you work with coding agents every day, you know this moment. You spent an hour yesterday settling
how something should be done. You explained why the obvious way was wrong. Today you open a new
session, and the agent suggests the obvious way.

It isn't being stubborn. It simply wasn't there.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/console-dark.png">
  <img src="docs/images/console-light.png" alt="The console: agents by project on the left, a conversation with one of them in the middle, the project's open work on the right">
</picture>

*The Osiris console. The agents and their words are made up, the page is the real one.*

## Why we built it

An agent only knows what is in front of it. When a session ends, or its memory is condensed because
it got too long, most of the reasons go with it. The code survives. Why the code looks that way does
not. You end up as the memory of the whole project, repeating yourself to every new session.

It gets worse with more than one agent. One decides something, another never hears of it, and the
promise a third one made last Tuesday is written down nowhere. Add a second program, say Crush next to
Claude Code, and each keeps its notes in a place the other can't see.

You can put things in a text file, and for a while that works. Then the file is long, half of it is
out of date, nobody knows who wrote which line, and every session has to read all of it.

## What Osiris does about it

It gives your agents one place to write down the few things worth keeping, and a cheap way to get
back only what they need right now.

| The problem | What happens instead |
|---|---|
| A new session starts from nothing | It reads what the last one left and carries on |
| Nobody remembers why | Every decision is kept with its reason, its author and its date |
| Promises get lost | A promise stays open until somebody closes it and says how |
| Old notes contradict new ones | A new decision replaces the old one, and the old one stays readable |
| Each program has its own memory | Claude Code, Crush, Codex and OpenCode read and write the same one |
| You can't see what they're all doing | A page in your browser shows every agent, its work and what waits for you |

It runs on your computer, and nothing you or your agents write is sent anywhere by Osiris. (If you use
Claude Code, the console asks its download server once a day which version is the newest. That's all.) What an agent reads from it does go to
that agent's model, like everything else the agent reads.

**Does it work?** We tested it once, on a small scale: one small model, twelve runs each. The second
session respected what the person had said earlier in 10 of 12 runs with Osiris, in 8 of 12 with
Claude Code's own memory, and in none without either. Sessions also read about twice as much text with
Osiris. That's encouraging, and it's no proof that Osiris beats the memory your program already has.
Try it on a project of your own and see.

## Get it running

You need Linux and three things:

- **git**
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, which installs Python programs
- **[Docker](https://docs.docker.com/engine/install/)**, switched on, because the records live in a
  database in a container

Then:

```bash
git clone https://github.com/asuramaya/osiris.git
cd osiris
./osiris setup
```

`setup` shows you its plan first: every file it would write and every download with its size. Nothing
happens until you type `yes`. If it finds Claude Code, Crush, Codex or OpenCode, it asks once whether
to connect them. It takes about a minute after the downloads.

At the end it prints the address of the console, normally http://127.0.0.1:8011/ui/. Open it.

<details>
<summary>What it costs, and which ports it uses</summary>

Measured on one Linux computer, so read every number as "about":

| What | How much |
|---|---|
| Disk | 0.8 GB: 0.2 GB of packages, 0.6 GB for the database's Docker image |
| Download, once | 45 MB of packages and 170 MB for the database image, plus Python 3.12 if you have none |
| Memory while running | 0.3 GB |
| What runs | the memory server, the console, and the database in a container |

It uses ports 8790 (memory server), 8011 (console) and 15432 (database). If one is taken, it stops and
says so, and you choose others with `--mcp-port`, `--console-port` and `--db-port`. A background worker
with Redis (port 16379) is left out unless you add `--with-worker`.

It makes its own passwords, keeps them in files only you can read and never prints them. It doesn't
touch an Osiris, a database or a tool entry it did not make. Running it again repairs.

To only look: `./osiris setup --check`. Without a keyboard: `./osiris setup --yes --claude` (or
`--crush`, `--codex`, `--opencode`).
</details>

## Your first five minutes

Start your agent in any project folder and tell it:

> Carry on with this project. The shared memory server knows where things stand.

It looks up what earlier sessions left. The first time there's nothing, and that's fine. Work as you
always do. When something gets settled, say "record that decision". Before you stop, say "leave a
handoff".

Now open a new session and say the same sentence again. This time it knows.

With Claude Code there are two things to know. It asks before it uses a tool of `osiris` for the first
time, so allow it. And a session that was already open when you connected Osiris doesn't see it: start
a new one. `claude -p` can't ask, so name the tools yourself:

```bash
claude -p "Carry on with this project. The shared memory server knows where things stand." --allowedTools "mcp__osiris"
```

You can write things down yourself too, without any agent:

```bash
./osiris decide "We name export files by the UTC day" --rationale "two teams overwrote each other" --repo my-project
./osiris search "UTC day"
```

`--repo` is the name of the project's folder. A session started there is shown the decision. Sessions
in other folders find it when they search.

## Working from the console

You can use Osiris without ever opening the console. But once you run more than two or three agents,
it's the place where you stop losing track.

- **Agents** lists every session by project and says in a sentence what each one is doing. Open one and
  you're in its conversation: write to it, send it pictures, answer its questions, follow its helpers.
- **Messages** shows what your agents say to each other, as conversations.
- **Map** draws decisions, promises and files as a picture you can walk through.
- **Beside a conversation** are the project's files with an editor, its open work, what's running, and
  what happened.

Press any line in a table and you get its **story**: what was asked, what was answered, what changed,
and the conversation at that moment.

Working with agents from the console needs Claude Code sessions that run in the background. Everything
Osiris remembers is visible either way. The full guide is [`docs/CONSOLE.md`](docs/CONSOLE.md).

## Looking after it

**Back up.** Do it before you rely on it, not after.

```bash
./osiris setup --backup          # a copy of your records
./osiris setup --backup-status   # is there a copy, and how old
./osiris setup --restore FILE    # put a copy back
```

A copy does not hold your encryption key. Keep `~/.config/osiris/soul.key` somewhere else as well, or
the stored session text in a restored copy can't be read. And only restore copies you made yourself: a
restore runs with full rights over the database, so a stranger's file could run its own code. For
records from other people there is `./osiris import-records FILE`.

**After a restart** of the computer nothing runs until you say `./osiris setup --yes`. To have it start
by itself, use `./osiris setup --autostart`, and `./osiris setup --no-autostart` undoes that.

**Moving to a new computer:**

```bash
./osiris setup --backup          # old computer: take the copy, the .json beside it and soul.key along
./osiris setup --yes --claude    # new computer: it gets ports, passwords and connections of its own
mv ~/.config/osiris/soul.key ~/new-soul.key && cp soul.key ~/.config/osiris/    # the old key opens old text
./osiris setup --restore FILE    # your records take the place of the empty ones
```

The two don't talk to each other afterwards. Stop the old one with `./osiris setup --stop`.

**Leaving** should be as easy as arriving. `./osiris setup --uninstall` stops everything, puts your
tools' settings back as they were, and keeps your records and tells you where they are. Add `--check`
to see the list first. To delete the records too, you name the install, which `--check` prints:

```bash
./osiris setup --uninstall --delete-data osiris-install
```

## How it works

```
   Claude Code, Crush, Codex, OpenCode, any MCP client          you
                    |                                            |
                    v                                            v
          memory server (port 8790)                     console (port 8011)
                    \                                            /
                     v                                          v
                       one door for every write (the Actions API)
                                        |
                                    Postgres 16
```

The agent programs reach Osiris over the Model Context Protocol, so any program that speaks it can join.
You reach it with a browser or the `osiris` command. Everything listens on `127.0.0.1` only.

A few choices explain most of the design:

- **One door for every write.** Agents, importers and the console all write through
  `src/actions/core.py`. That's what lets us promise the next two points.
- **Nothing is overwritten.** Each change is an event added to the history. Mistakes are mended by a
  further event, so you can always see what was believed, when, and by whom.
- **Every fact says how it is known.** Something you said outranks something a program inferred. When
  two sources disagree, both stay, with their grade.
- **Reading is small on purpose.** A session gets a short brief, then asks for what it needs. A memory
  read in full every time is just a longer prompt.
- **An agent is more than one session.** Sessions end, so Osiris keeps the line: the next session takes
  up the same role, with the same mailbox and the same promises.
- **Session text is encrypted** where Osiris stores it.
- **No program's file format leaks in.** Each agent program has one adapter, and nothing else needs to
  know how it stores its sessions.

Under the hood it's Python 3.12, FastAPI and Postgres. The console is plain JavaScript without a build
step. [`ARCHITECTURE.md`](ARCHITECTURE.md) has the full picture, and
[`docs/REFERENCE.md`](docs/REFERENCE.md) lists every tool, setting and table.

**Want to see a handoff happen?** This plays three sessions, Claude Code, then Crush, then Claude Code
again, each picking up what the last one left:

```bash
uv run python scripts/demo_handoff.py
```

The programs are real and only the model is scripted, so it needs no key. It uses a throwaway folder and
database and never touches your own memory. You need Claude Code, Crush and Docker, and it downloads the
developer packages (several hundred MB).

## What it can't do yet

- `setup` works on Linux with Docker. On a Mac, on Windows or without Docker you're on your own for now:
  [`docs/INSTALL.md`](docs/INSTALL.md) shows the way by hand.
- It doesn't sync between computers.
- It brings no model and no agent. It remembers for the ones you have.
- Its tests don't run on GitHub, because that costs money. They run on the maintainer's computer before
  anything is published, and you can start the same checks by hand.

## Where to go next

| You want to | Read |
|---|---|
| use the console | [`docs/CONSOLE.md`](docs/CONSOLE.md) |
| connect another agent program | [`docs/CROSS_HARNESS.md`](docs/CROSS_HARNESS.md) |
| run it for a whole team of agents | [`docs/TEAM.md`](docs/TEAM.md) |
| look up a command | [`docs/CLI.md`](docs/CLI.md) |
| set up backups and keys | [`docs/BACKUP.md`](docs/BACKUP.md), [`docs/KEYS.md`](docs/KEYS.md) |
| know the ideas behind it | [`docs/OVERVIEW.md`](docs/OVERVIEW.md) |
| know what is planned | [`ROADMAP.md`](ROADMAP.md) |
| report a security problem, privately please | [`SECURITY.md`](SECURITY.md) |
| help | [`CONTRIBUTING.md`](CONTRIBUTING.md) |
| use it on public records | [`RESPONSIBLE_USE.md`](RESPONSIBLE_USE.md) |

Osiris is free software under the [AGPL-3.0](LICENSE). If something annoys you, open an issue and tell us
what you were trying to do. That helps more than anything.
