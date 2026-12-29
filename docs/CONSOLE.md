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
- **The search box** at the top finds agents, work, mail, settings and commands, and, as the answer
  comes in, threads, decisions and messages. `Ctrl+K` (or `/` when you are not typing) opens it. `Esc`
  closes it. See [Search](#search).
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

- **The path** at the top reads Global / project / agent. Press a part to change level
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
  when the right side is closed. For Global or a project it says how many agents work and how many
  things wait for you (the number on the Work tab).

## Global and a project

Press Global, or a project's name, in the path. A browser that has stored nothing yet opens on Global.

- **Global** starts with **For you**: what waits for you, as messages from the agents that
  asked, newest first. Press one and the box at the foot says who you are answering. With nothing
  waiting the part is not drawn. Under it stands the [table](#the-table) of all things. A switch,
  **Table | Map**, shows the same things as one picture: the [Map](#map).
- **A project** has a switch of three: **Conversation | Table | Map**. The conversation is the
  project's own: what needs you stands in it as messages and you answer in the box at the foot, or press
  **You decide** (the choice goes back to the agent) or **Later** (this evening, tomorrow, next week, or when it
  changes); with nothing waiting it shows the newest messages. The box writes to the one you wrote to last, else to the
  project's lead when it has one, else to everyone. The table is every thing of the project. The map is the project
  from the inside: its agents, and around each what it made, the newest nearest. What you chose is kept for each
  project in this browser.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/global-table-dark.png">
  <img src="images/global-table-light.png" alt="Global: what waits for you, then the table of all things with its groups, a filter and the line of what is new">
</picture>

*Made-up agents and words; the page is the real one.*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/project-switch-dark.png">
  <img src="images/project-switch-light.png" alt="A project with the switch Conversation, Table and Map">
</picture>

*Made-up agents and words; the page is the real one.*

## The table

One line for each thing, newest first. The head offers two orders for the last column, **Made** (when it was
made) and **Moved** (when something last happened to it). Each line: what it is called, who made it, the project (on Global only), what
kind it is and when. A press on a line opens its [story](#the-story-of-one-thing).

- **The title** is the writer's own headline where one was written. Otherwise it is the first whole thought of
  the words, in plain letters: a label in front (a heading, a branch and its hash), the ids inside, and words
  in capitals are taken out or made plain. Only what is shown changes: the story holds the whole text and
  search finds every word.
- **Kind**, **Made** and **Moved** at the head sort the whole list, not only what is on screen.
- **The groups** (Work, Changes, Messages, Agents and people, Knowledge, Suggestions) narrow it. They are the
  same chips as over the Map, and a group you chose stays chosen when you change between Table and Map.
- **Filter by words** is the box at the top of the table.
- **New since you last looked.** Where there is something new a line says how many, and a press shows only those;
  new lines carry a small dot. What you looked at last is kept for each place in this browser only, and moves
  on when you leave the page, never while you read.
- Long lists are read in as you scroll; nothing is paged.

## The story of one thing

Press a decision, a work item, a commit or a message, anywhere it stands (a table, a project's page, the
work at the right, a name in a conversation). Its story opens over the middle of the page. `Esc` or Close
closes it and leaves the page under it as it was. Back goes one step when you went from one story to the next.

- **Asked, answered, changed.** What was asked for, who asked and when; what was answered or decided and how
  long after; what changed, with its files by name (many files are folded by folder, and a press on a file opens
  its change in the middle). A part that nothing records says so: nothing is guessed.
- **Before and After.** The two buttons at the top, or `Left` and `Right`, go to what the same agent did
  just before and just after. What a program wrote on its own is left out.
- **The conversation then.** Where Osiris can tell the moment in the agent's conversation, the lines round it
  stand at the side, drawn as in the chat, the moment on a slightly stronger ground, and **Open in the chat**
  goes to that place. Where it cannot be sure, nothing is shown in its place.
- **Times** say "2 hours ago" and the day and the clock beside it, so asked, answered and changed can be told apart.
- **Reopen** brings a finished work item back; **technical details** at the foot are folded and read when opened.
- **Other things** (an agent, a file, a reference, a practice, a project and more) have the same place with what is
  known of them and what they are linked with, in words ("used by 3 decisions"). Under a group, **Show all** reads
  every link.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/story-dark.png">
  <img src="images/story-light.png" alt="The story of a mail: what was asked, what was answered, what changed, what the same agent did before and after, and the mails at the side">
</picture>

*Made-up agents and words; the page is the real one.*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/story-other-dark.png">
  <img src="images/story-other-light.png" alt="The story of a reference: what it says, who made it, and what it is linked with in words">
</picture>

*Made-up agents and words; the page is the real one.*

## Names in a conversation

Where an agent's words, or a message from another agent, name a decision, a work item, a commit or a message (its
address, the first letters of its id, a commit hash, or "mail" and a number) and Osiris knows it, the name is a
quiet link, with a dotted line under it. A press opens its story beside the conversation; `Esc` returns to the same
place in the conversation. Nothing inside code is linked, a name nobody knows stays plain words, and your own words
are never changed.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/name-in-chat-dark.png">
  <img src="images/name-in-chat-light.png" alt="A conversation in which two names are links with a dotted line">
</picture>

*Made-up agents and words; the page is the real one.*

## Since you last looked

Global starts, under For you, with one line of what finished or failed since you last looked, and a table says
how many things are new (see above). Both are kept in this browser only.

## Search

The box at the top searches in this order: what is open (its own lines, work and mail, at once), mail, agents
(by a few letters of the name), then everything: settings, commands, threads, decisions and messages as the
server answers. A hit opens where it lives, and what it finds in the graph opens as a story. The address of the
page names the place, so Back and reload return to it.

## Messages

Messages are mail between you, agents and projects. Two people have one conversation for
good; each exchange in it is a thread that folds when answered and is answered where it
stands. What programs wrote on their own is one quiet row for each project. The
Messages tab on the right holds the same conversations in groups: open, for you, older, finished and
automatic.

## The right side

Five tabs, the same ones in the same order at three levels (Global, a project, an agent). The tab
stays when you change level, and nothing on the right side moves when you do.

| Tab | Holds |
|-----|-------|
| Files | the folder and its changes; for a project its worktrees, for Global each project as a line that opens onto its folders |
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

Everything in one picture. **Map** in the rail and **Map** beside **Table** on Global open the same one. Drag to
move, turn the wheel to come nearer, and press a thing to go one step in:

1. **Everything.** One cloud for each project: its size is how many things it holds, its brightness when it last
   moved. The agents stand round the project they work in, and a line joins each pair that wrote to each other.
   Projects led by the same agent stand together as that agent's system.
2. **A system.** Its projects alone, with how much each holds.
3. **A project.** Its agents, and round each what it made, the newest nearest, in the shape of its kind. 1 day to
   All at the foot choose how far back.
4. **One thing and its ties.** Press a thing and its [story](#the-story-of-one-thing) opens at the right while the
   picture stays. **What it is tied to** then shows it in the middle, with what it cites, answers or belongs to on
   both sides. Press one of those and it becomes the middle.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/global-map-dark.png">
  <img src="images/global-map-light.png" alt="Everything as a map: a cloud for each project, the agents round it, a line for each pair that wrote to each other, three projects as one system">
</picture>

*Made-up agents and words; the page is the real one.*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/project-map-dark.png">
  <img src="images/project-map-light.png" alt="One project from the inside: its agents, and round each what it made, the newest nearest">
</picture>

*Made-up agents and words; the page is the real one.*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/map-ties-dark.png">
  <img src="images/map-ties-light.png" alt="One thing in the middle with what it is tied to on both sides, and its story at the right">
</picture>

*Made-up agents and words; the page is the real one.*

- **The path** at the top says where you are; press a part of it, **Back** or `Esc` to go out again.
- **An agent** pressed opens its conversation at the right.
- **The filters** are the table's: the groups, **Filter by words** and the projects chosen in the bar at the top.
  What you choose here stays chosen in the table, and the other way round.
- **The slider** at the foot shows the picture as it was at an earlier time.
- **What is not drawn** is said under the picture with its number; press the number to see those things as a table.
- **Show all as dots** draws every single thing at once, with **Today**, **This week** and **Everything** to choose how far
  back. How the dots are laid out is a group in Settings.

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

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/phone-story-dark.png">
  <img src="images/phone-story-light.png" alt="The story of a mail on a phone, with Before and After on a row of their own">
</picture>

*Made-up agents and words; the page is the real one.*

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/phone-map-dark.png">
  <img src="images/phone-map-light.png" alt="The Map on a phone: the same clouds and agents, upright, with the groups in one row and the switch Table and Map">
</picture>

*Made-up agents and words; the page is the real one.*

On a narrow screen the console shows one part at a time: the list, the conversation or the right
side, with a way back to the list. A story opens over the page it was pressed on, with Before and After on a
row of their own. In a table the key and the status are left out so the summary has the width. The conversation and the
table work the same, with things to press large enough for a thumb. **Map** there is the
same picture, held upright: two fingers bring it nearer, a tap goes one step in, and a story, a conversation or
**Details** opens over it, with **Back** at the top. What a thing is tied to stands under it in one column. **Every
dot** needs a wider screen.
