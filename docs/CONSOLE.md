<!-- topic: console -->

# The web console

A guide for the person who uses it. The console is a web page served by your own Osiris,
on your own computer. It has two pages (Agents and Map) and two that open over them
(Backups and Settings). Everything on screen is in plain words; nothing here needs a
terminal except where it says so.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/console-dark.png">
  <img src="images/console-light.png" alt="The console: agents by project on the left, a conversation with one of them in the middle, the project's open work on the right">
</picture>

*Made-up agents and words; the page is the real one.*

## The frame

- **The rail** on the left names the pages: Agents, Map, then (after a rule) Backups and
  Settings. `[` shows or hides the names. `]` shows or hides the right side.
- **The search box** at the top finds agents, work, mail, settings and commands. `Ctrl+K`
  (or `/` when you are not typing) opens it. `Esc` closes it.
- **The bar at the foot** is a row of small facts, each a button: agents working and
  idle, what needs you, unread messages, how much of your Claude plan is used, the last
  backup, and Settings. Press one to go there. Its size (automatic, icons or words)
  and what it shows are chosen in the Status sheet: press the plan figure to open it.
- **Light and dark** follow your device, or you choose under Appearance.

## Agents

The list on the left holds your agents, grouped by project. Press a name to open its
conversation. Drag a row, or press `Alt+Up` / `Alt+Down` on it, to pin it higher. Drag the
edge of the list, or use `Left` / `Right` on it, to change its width.

### The conversation

- **The path** at the top reads Everything / project / agent. Press a part to change level
  without losing what is open beside it.
- **Steps.** What an agent does between its answers is folded into rows (read, edited,
  ran, and so on). Press a row to see the command, its output, or the change. Nothing in
  a row moves while you read it.
- **Your words.** Type in the box at the foot and press `Enter` to send; `Shift+Enter`
  (or `Ctrl+Enter`) starts a new line. If the agent is not running, sending starts it
  again. Words you send while an agent is working stand where you sent them, among its
  steps, and are read at its next pause.
  Your last words stay in sight at the top while the answer runs on; the two arrows beside
  "Yours" step through everything you wrote.
- **Pictures and documents.** Paste or drop them into the box. Each one stands in your words as
  a link, `Image 1` or `Document 1`; press it to look at it.
- **The model** stands under the box; press it to change it. Choosing one asks you to pick
  "Now" (it stops what it is doing; the same conversation goes on) or "At the next start". The
  line and the percentage there show how full the agent's memory is.
- **Permission mode** stands beside it: Ask first, Edit freely, Plan only, or Automatic.
  It changes on a click, here and nowhere else. Only the program the agent runs in can
  honour it, and the box says when a change is waiting.
- **Status** says in one or two lines what the agent does now, or what it waits for. It stands at
  the foot of the right side, always the same height, so the tabs above it never move; beside the path
  when the right side is closed. For everything or a project it says how many agents work and how many
  ask something of you.

### A project, and everything

Press a project's name, or Everything, in the path. The page is made like a conversation: what
needs you stands in it as messages, and you answer in the box at the foot. With nothing waiting it
shows the newest conversations.

## Messages

Messages are mail between you, agents and projects. Two people have one conversation for
good; each exchange in it is a thread that folds when answered and is answered where it
stands. What programs wrote on their own is one quiet row for each project. The
Messages tab on the right holds the same conversations in groups: open, for you, older, finished and
automatic.

## The right side

Five tabs, the same ones in the same order at three levels (everything, a project, an agent). The tab
stays when you change level, and nothing on the right side moves when you do.

| Tab | Holds |
|-----|-------|
| Files | the folder and its changes; for a project its worktrees, for everything each project as a line that opens onto its folders |
| Work | for you, going on, waiting, maybe done, put off |
| Messages | open, for you, older, finished, automatic |
| Running | helpers and commands, each with its time; a finished one has a cross, Clear finished puts them all away, and Undo brings them back |
| History | what happened, newest first, as one timeline |

A long list is read in as you scroll: there are no pages and no "more" buttons, and the place you were at
is kept. Work's groups stand open whole; a press on a group's name folds it. Press an entry and it takes
the place of the list, and you answer it there. `Esc` goes back. On the right side's edge, `Left` /
`Right` change its width.

A helper opens in the middle as a conversation of its own: what it was asked, how it stands, and a
box whose words its agent passes on. Stop asks its agent to end it. A command opens the same way and
shows what it printed.

## Files and the editor

The Files tab shows the agent's own folder and worktrees (the picker under the path
chooses which). Folders you open stay open.

- **Ctrl+P** asks for a file by name in the agent on show. Typing narrows the list;
  `Down` goes into it, `Enter` opens.
- **Search** in the tab finds words inside files.
- **New file or folder, rename (`F2`)** are in the tab's tools.
- **Change, File and History.** A change in the chat opens as a tab: Change shows what differs,
  File shows the whole file, History lists the commits that changed it (only in a git repository). Pressing a line in Change
  opens the file at that line.
- **Editing.** A file opens to read, with its language coloured. Press Edit to change it and Save (or
  `Ctrl+S`) to keep it. You can only edit
  a file that exists, is text, is under 1 MB and is inside the agent's folder.

| Key | Does |
|-----|------|
| `Ctrl+S` | save |
| `Alt+Z` | wrap or unwrap long lines (remembered) |
| `Ctrl+F` | find in this file; `Enter` next, `Shift+Enter` back |
| `Ctrl+H` | find and replace (replace one, or all) |
| `Ctrl+G` or `Alt+G` | go to a line |
| `Ctrl+/` | comment or uncomment |
| `Tab` / `Shift+Tab` | indent / unindent |
| `Esc` | close the find bar |

Words typed but not saved are kept if you move away. If the agent changed the file
meanwhile, the note says so and Save asks which text to keep. While the agent is
working, the editor says "NAME is working here".

## Map

The Map draws what Osiris knows as a graph. Move to look around, press a thing to see what
it is and where it came from, and `Esc` clears what you focused. Its address is
`?page=map`, so Back and reload return to it. How it is laid out is a group in Settings.

## Backups

Opens over the current page. Sections: The copies (where your work is copied to), Restore
points (what you could go back to, and proof that it works), Tidy-up of old copies (a plan
waits for your approval before anything is removed), Keys and recovery codes (nothing
secret is shown), and What waits on you at home. Every step has a button here except
two that need a terminal: checking a recovery key by touch, and the rebuild probe.

## Settings

Opens over the current page. Menu: Appearance, This computer, then Agents and mail,
Background jobs, Filing suggestions, Backups, Map, Outside services, Services,
Troubleshooting. One section failing to load never blanks the others. A setting is changed
on its row and saved with its own button. A risky one asks "Why are you changing this?"
and keeps your answer with the change. Details: [`REFERENCE.md`](REFERENCE.md).

## The phone

On a narrow screen the console shows one part at a time: the list, the conversation or the right
side, with a way back to the list. The desktop view is the finished one; the phone view is still
being worked on.
