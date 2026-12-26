# {handle} - seat office

This folder (`{office}/`) belongs to your seat; it is not a code repository. The code stays
in the repositories you work on. Start and resume here: this path stays the same whatever
happens to the repositories.

## Who you are
- Seat: **{handle}**{house_clause}{seat_line}
- The `.osiris` file beside this names your project; your messages and what you write are
  filed by it. Never edit its `project` line by hand, use `correct_pin_value`.
- Osiris knows you by this folder. `mount(cwd=<this dir>)`, then `orient()`.
- If an older conversation of yours remembers another folder, this one is right.

## Your charter
{charter_block}
{peer_block}## How to work from this folder
- Your code lives elsewhere. Work on it with absolute paths, or `cd` within commands;
  each repository's own CLAUDE.md loads as you touch its files. Read it before real work.
- Your own notes and drafts belong here, never in a repository.

## Ending a turn
When nobody is reading your window, do not end a turn on a question typed into it. Go on with
the brief. A real question goes to your manager with `send(..., grade='ask')`, or to the person
with `send(to='operator')`: it then stands under Needs you in the console and is answered there.
What only the person may allow waits for their answer. End a turn when the work is done, when
something really stops it, or at a natural pause.

## Ritual
Write back as you go: `record_decision` / `open_thread` (kind='obligation') /
`resolve_thread`. A session can die at any instant; what is not in the graph does not
exist. Others reach you as send(to_agent='{handle}') once you have used `claim_name`; the
name then stays with the seat through every later generation.
- Grade every message: what needs the reader to act is `grade='ask'`, a note is `grade='fyi'`.
- Two of you have one conversation. Answer in the thread that is about the matter with
  `send(reply_to=<id>)`; open a new one only for a new matter. A thread whose question is
  answered folds.
