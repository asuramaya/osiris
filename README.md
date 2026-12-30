# Osiris

Osiris keeps what you and your coding agents decided, promised and handed over, with the
reason and who wrote it, in one small server on your own computer. It is there when the next
session starts, and the next agent (the same program or another one) can read it. Claude Code,
Crush, Codex and OpenCode can all read and write it.

## Before you start

You need a Linux computer with three things installed:

- **git**, to fetch the code (`git --version` shows whether you have it).
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, which installs Python
  programs and their packages.
- **[Docker](https://docs.docker.com/engine/install/)**, running. Osiris keeps its records in
  a database that runs in a container, so Docker has to be on.

## What it costs

Measured on one Linux machine, so read every number as "about":

| What | How much |
|---|---|
| Disk | 0.8 GB: 0.2 GB of packages, 0.6 GB for the database's Docker image |
| Download, once | about 45 MB of packages (summed from the lock), 170 MB for the database image, and a Python 3.12 of its own if your computer has none (uv fetches it; the size was not measured) |
| Memory, running | 0.3 GB in all |
| Programs running | the memory server and the console (two small Python programs) |
| Containers running | the database |
| Time to install | about a minute after the downloads |

It all runs on your computer and nothing is sent anywhere by Osiris. What your agent reads
from it goes to the agent's model like everything else the agent reads.

## Install, in one command

```bash
git clone https://github.com/asuramaya/osiris.git
cd osiris
./osiris setup           # shows what it will do, then asks before it does anything
```

`./osiris` is a small program in the folder that runs the `osiris` command with the right
packages for your install (it fetches them the first time, and never the developer tools).
Use it for every command on this page.

`setup` looks first: it prints the plan, every file it would write and every download with
its size, and acts only when you type `yes`. If it finds Claude Code, Crush, Codex or OpenCode
on your computer it names them, shows the one file it would add an entry to for each, and
asks once whether to connect them. It starts everything on its own ports, makes its own
passwords (in files only you can read, never printed), and to prove it works it writes one
first decision, "Setup: Osiris is installed and can remember" (in a project called
`first-project`; your own projects are separate). It never touches an Osiris, a database or a tool entry it
did not make, and running it again repairs.

It needs ports 8790 (the memory server), 8011 (the console) and 15432 (the database) free; if
one is taken it stops and says so, and `--mcp-port`, `--console-port` and `--db-port` choose
others. (A background worker and Redis, port 16379, are left out of a small install; add them
with `--with-worker`.)

Without a keyboard or with `--yes` it connects nothing and prints the exact command that
would (`./osiris setup --yes --claude`, or `--crush`, `--codex`, `--opencode`). To only
look: `./osiris setup --check`.

When it has finished it prints a line, `Console: http://127.0.0.1:8011/ui/` (with the port you gave
with `--console-port`, if you did). Open that address in your browser: it is the console. With no agent connected yet it already
shows the first decision and the table, the map and the story of everything Osiris holds; see
[the console](#the-console).

## First use, in one minute

Start your agent in any project folder and say:

> Carry on with this project. The shared memory server knows where things stand.

The agent reads what earlier sessions left, and when it settles a question or makes a promise
it writes that down with the reason. Ask it to "record that decision" or "leave a handoff"
when you want that explicit. In a new session, with the same program or another one, say the
same sentence: it finds the decisions, the open promises and the handoff.

With Claude Code, two things to know. It asks before it uses a tool of `osiris` for the first
time: allow it. And a session that was already open when you connected it does not see Osiris:
start a new one. `claude -p` cannot ask, so name the tools yourself:

```bash
claude -p "Carry on with this project. The shared memory server knows where things stand." --allowedTools "mcp__osiris"
```

You can write and look yourself, without any agent. `--repo` is the name of the project's folder,
here `~/my-project`: a session started in that folder is shown the decision, a session in
another folder only finds it by searching.

```bash
./osiris decide "We name export files by the UTC day" --rationale "two teams overwrote each other" --repo my-project
./osiris search "UTC day"
```

## The console

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/console-dark.png">
  <img src="docs/images/console-light.png" alt="The console: agents by project on the left, a conversation with one of them in the middle, the project's open work on the right">
</picture>

*Made-up agents and words; the page is the real one.*

The console is a page in your browser, at http://127.0.0.1:8011/ui/. It shows everything Osiris holds
(its table, its map, the story of each thing) whether or not an agent is running. If your agents are
Claude Code sessions that run in the background, you can also work with them from there and leave the
terminal closed:

- **Agents**: every session by project, what it is doing now, and its conversation. You write to it
  in the box at the foot, send it pictures, answer its questions and follow its helpers and commands. An agent that is not running can be read too, all its earlier sessions in one scroll, and searched, without starting it.
- **Global and a project**: Global starts with what waits for you, and a table of all things under it;
  a project is shown as its conversation, a table or a map, as you choose. A line in a table opens the
  **story** of that thing: what was asked, what was answered, what changed, what the same agent did before and
  after, and the conversation at that moment. Names of decisions, work items, commits and messages in a
  conversation are links to their stories. The table tells you what is new since you last looked and filters by words.
- **Beside a conversation**: four tabs, the same at every level: files (with an editor and their changes),
  open work, what is running, and what happened. Messages stand in the middle. Long lists are read in as you scroll.
- **Map**: the decisions, promises and files as a picture you can walk through; Global and every project
  have a map of their own. Backups and Settings open over either page.

It shows and changes only what is on your own computer. The guide is
[`docs/CONSOLE.md`](docs/CONSOLE.md).

## A handoff you can watch

`uv run python scripts/demo_handoff.py` plays three sessions in a throwaway folder and database:
Claude Code decides how export files are named and promises the export command; Crush starts
with nothing in its head, reads that, writes the file, closes the promise and leaves a handoff;
a new Claude Code session reads Crush's handoff and closes the last promise. The programs and
their connections are real; only the model is scripted, so it needs no key and your own memory
is never touched. It needs Claude Code, Crush and Docker
installed, and downloads the developer packages (several hundred MB). Add `--with codex` or
`--with opencode` to play Codex or OpenCode in Crush's place: each of the four has been run
that way here, with a scripted model, reading the handoff another program left, writing one decision and closing one
promise, checked in the database and not in the program's own words.

## Back up

```bash
./osiris setup --backup          # a copy of your records, and how to put it back
./osiris setup --backup-status   # is there a copy, and how old
./osiris setup --restore FILE    # put a copy back
```

`--restore` checks the copy, copies what is there now, and restores into a second database; only
when that one is whole and brought up to the present version do the two change places. If anything
goes wrong before, your records stay as they were. Only put back copies you made yourself: a copy is
restored with full rights over the database, so a file made by somebody else can run its own code.
For records from other people there is `./osiris import-records FILE`.

The copy does not hold the encryption key (`~/.config/osiris/soul.key`): keep that somewhere
else too, or the stored session text in a restored copy cannot be read.

## Moving to a new computer

```bash
./osiris setup --backup          # old computer: take the copy, the .json beside it and soul.key along
./osiris setup --yes --claude    # new computer: it gets ports, passwords and connections of its own
mv ~/.config/osiris/soul.key ~/new-soul.key && cp soul.key ~/.config/osiris/    # the old key opens old text
./osiris setup --restore FILE    # your records take the place of the empty ones
```
From then on the two go separate ways: what one learns the other does not. Stop the old one with
`./osiris setup --stop`.

## After a restart, and leaving

After a restart of the computer nothing runs until you run `./osiris setup --yes`
(about twenty seconds). To make that happen by itself, `./osiris setup --autostart`
(`--no-autostart` undoes it).

To leave: `./osiris setup --uninstall` (add `--check` to see the list first) stops
everything, puts your tools' settings back exactly as they were, removes the containers and
**keeps your records**, saying where they are. Deleting them too takes one more word,
the name of the install, which `./osiris setup --uninstall --check` prints:

```bash
./osiris setup --uninstall --delete-data osiris-install
```

## What we measured

In a small test (one small model, twelve runs each) the second session respected what the
person had said in an earlier one in 10 of 12 runs with Osiris, 8 of 12 with Claude Code's own
memory and none without either. That is no proof that it beats the built-in memory, and
sessions read about twice as much text with it.

## What it does not do

- It does not run its tests on GitHub: a run there costs money, so they run on the maintainer's own computer and a
  pull request is not held for a check on GitHub (the same checks can be started by hand there).
- It does not run through `setup` on a Mac or Windows, or without Docker (by hand:
  [`docs/INSTALL.md`](docs/INSTALL.md)).
- We have not shown that it beats the memory your own program may already have.
- It does not sync between computers, and it includes no model or agent: it remembers for the
  ones you bring.

## More

[`docs/CONSOLE.md`](docs/CONSOLE.md) (the web console) · [`docs/INSTALL.md`](docs/INSTALL.md) (by hand) ·
[`docs/CLI.md`](docs/CLI.md) (every command) · [`docs/BACKUP.md`](docs/BACKUP.md) ·
[Running it for a whole team of agents](docs/TEAM.md) ·
[the ideas behind it](docs/OVERVIEW.md) · [`ARCHITECTURE.md`](ARCHITECTURE.md) ·
[`SECURITY.md`](SECURITY.md) · [`ROADMAP.md`](ROADMAP.md) · [`CONTRIBUTING.md`](CONTRIBUTING.md) ·
[using it on public records](RESPONSIBLE_USE.md) · [`LICENSE`](LICENSE) (AGPL-3.0)
