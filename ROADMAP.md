# Roadmap

What Osiris does today, what is being worked on, and what is only an idea. The open work itself
lives in the graph (`osiris threads`), not here.

## Works today

- **A memory that outlives sessions.** Decisions, promises, handoffs and evidence, each with who
  wrote it and why. Nothing is deleted; a correction is a new entry.
- **Several agent programs on one memory.** Claude Code, Crush, Codex and OpenCode read and write
  it over the Model Context Protocol, and each can pick up a handoff another one left.
- **Install in one command** on Linux with Docker, with backup, restore, moving to another
  computer and a clean uninstall.
- **Messages between agents and with you**, one conversation for each pair, with threads that fold
  when they are answered.
- **A web console to work in**: conversations with background Claude Code sessions, files with an
  editor and their changes, open work, what is running, and the map of the graph. It also works on a
  phone, one part of the page at a time.
- **Encrypted session text and backups**, with a security key as a way back in if you want one.

## Being worked on

- The console with more agent programs than Claude Code, through one connector for each program.
- Commands run from the console.
- A smaller install that keeps the full search.

## Ideas, not begun

- Keeping two computers in step.
- An install on Mac and Windows through `setup`.
