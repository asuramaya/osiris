<!-- topic: console -->

# The web console

A guide for the person who uses it. The console is a web page served by your own Osiris,
on your own computer. It has three places (Agents, Messages and Map) and two pages that open
over them (Backups and Settings). Everything on screen is in plain words; nothing here needs a
terminal except where it says so.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/console-dark.png">
  <img src="images/console-light.png" alt="The console: agents by project on the left, a conversation with one of them in the middle, the project's open work on the right">
</picture>

*Made-up agents and words; the page is the real one.*

## The frame

- **The rail** on the left names the places: Agents, Messages, Map, then (after a rule) Backups and
  Settings. Each has a plain line sign of one hand (two people, a speech frame, a folded map, a stack,
  three sliders); the same signs stand in the bar at the foot and in the search list. On a phone the
  three places are the tabs of the bar at the bottom. `[` shows or hides the names. `]` shows or hides the right side.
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
edge of the list, or use `Left` / `Right` on it, to change its width. Projects that one agent
leads are a **system**: one heading, one filter, one page that sums them up.

### How an agent looks

A small mark in front of the name, and the same words in the list, the head of the conversation, the
right side and the Map. The shape tells the marks apart as well as the colour.

- **Working**: a full green dot.
- **Waiting for a running command**: a half-full blue dot. Its turn is over, but a command it
  started still runs, so it is not asleep. After two hours of that it counts as idle.
- **Condensing its memory**: a ring with a small dot. It is busy with itself; nobody is asked and
  nothing you write is typed in until it is done (see [Condensing](#condensing)).
- **Needs you**: a full amber dot. A question waits for you.
- **Idle**: a hollow ring, with how long (the session is there, nothing runs).
- **Not running**: a short dash. There is no session; the row has a **Start** button, and its name
  opens what it said (see [An agent that does not run](#an-agent-that-does-not-run)).

Pressing **Start** says at once that the agent is being started, with the seconds counting. If it does
not come up the row says why and offers **Try again**.

### The conversation

- **The path** at the top reads Global / project / agent. Press a part to change level
  without losing what is open beside it.
- **Steps.** What an agent does between its answers is folded into rows (read, edited,
  ran, and so on). Press a row to see the command, its output, or the change. Nothing in
  a row moves while you read it.
- **Your words.** Type in the box at the foot and press `Enter` to send; `Shift+Enter`
  (or `Ctrl+Enter`) starts a new line. If the agent is not running, sending starts it
  again, with your words as its first message. Words you send while an agent is working stand where you sent them, among its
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
- **A question with choices** stands in the chat as a card, and the same card in For you: every
  choice with its description, a line for your own words, and one button that sends all answers.
  While it waits, what you type in the message box counts as your answer, and nothing else is typed
  into that agent. A plan stands there with Go ahead and Change it.
- **This chat** (under the box) holds what you may do with the chat itself, each only on your click:
  **Condense now** (you may say what it should keep), **Condense at** (the size at which this chat
  condenses, see [Condensing](#condensing)), **New chat in the same place**, and **Wake it every so
  often** (see [Wake periods](#wake-periods)). A new chat stops the running one, says which commands
  stop with it, and leaves the earlier chat readable. All of these are refused in words while the
  agent is in the middle of a turn.
- **Continue from here** stands in the head of every message, yours and the agent's. A press asks
  where the copy would end, and nothing happens before the second click: a copy of the chat up to the
  end of that message's turn goes on as a new chat. The chat you are in stays readable (and is stopped,
  the question says so, if it runs); files and changes made after that point stay as they are.
- **Status** says in one or two lines what the agent does now, or what it waits for. It stands at
  the foot of the right side, always the same height, so the tabs above it never move; beside the path
  when the right side is closed. For Global or a project it says how many agents work and how many
  things wait for you (the number is also in the bar at the foot).

### An agent that does not run

An agent's conversation is kept whole, line for line, so it can be read without starting anything.
Press the name of a row that says **Not running** (or **Read what it said** on a generation in History,
on the right) and its conversation opens at once, from the file Claude Code wrote or, where that file
was cleaned away, from Osiris's own copy. Looking never starts a process.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/not-running-dark.png">
  <img src="images/not-running-light.png" alt="An agent that is not running: its row in the list with Start, its conversation in the middle, and a box that says sending starts it again">
</picture>

*Made-up agents and words; the page is the real one.*

- **The head** says "Not running, last at work 22 December". On a phone the date is the first quiet
  line of the conversation.
- **Older sessions** follow without a break: scrolling up goes on into the session before, as often as
  there is one, until "This is where it began."
- **A place found by the search** (see [Search](#search)) opens with that line in view. The round arrow
  at the edge, **Go to the newest**, goes to the end; scrolling down reads on over the same joints.
- **A copy kept by Osiris** is opened with the key that seals it, once for each page and forgotten
  after it, so a page from the copy takes about two seconds and a page from a file a fraction of one.
  Nothing is written back to the disk.
- **No session at all.** Where nothing is linked to an agent and nothing is found in its folder, the page
  says so in words.
- **The box** says "Sending starts it again". Only sending, or **Start** beside the name, starts the agent.

### Condensing

A chat that has run long is **condensed**: its agent keeps a short account of what it knew and goes on
from there. Osiris first asks the agent to hand over what it knows (to write down its decisions and a
note for whoever comes next), then condenses.

- **When.** At a size you can choose. Where nothing is set the point is 70% of what the model holds.
  **Condense at**, in This chat, sets it for one agent; **Where chats condense**, under This computer in
  Settings, sets it for a model, and the program's own point beside it (the program condenses by itself
  at that one). A new value counts at the next hand-over, and changing it condenses nothing. Osiris's
  point is at most nine tenths of the program's, so the hand-over comes first. **Condense now** does it at
  once; it never happens without you or the size.
- **In the middle of a very long turn** the button says what it will do before you press it. The turn is
  stopped at the next free moment (no call open, no helper, no background command; ten minutes are tried,
  then nothing is stopped and the line says so), the agent is woken in the same chat with the same
  model and permission mode and writes its hand-over, is condensed, and is told to go on. If the
  hand-over does not come it is not condensed: it is told to go on. A call that has no known result is
  named to it. A standing watch (a mail watch, say) does not hold the turn: it ends with the stop, and
  the agent is told which watches ended, by their descriptions, to start them again. A stop is refused
  where the chat shows another model or mode than the program would bring it back on, and an agent
  that comes back looser is stopped again. **Go back to before the last cut**, in This chat, starts a copy of the chat as it was
  just before the cut; the conversation comes back, not the files changed since.
- **While it runs** the agent's mark is a ring, and a line at the foot of the chat says "Its memory is
  being condensed since 14:05" and who asked (you, Osiris at a number, or "it was full"). Nothing is
  asked of the agent meanwhile.
- **What you write** to it meanwhile stands in the chat at once, says "Goes out when its memory is
  condensed", has **Take back**, and goes out by itself, once. Its wake periods wait too.
- **Afterwards** a quiet line stays in the conversation: when, who asked, how long it took, and how much
  the agent held before and after.

### Wake periods

An agent can be woken again and again, by mail, so that it looks at what is waiting and goes on. Open
**This chat**, then **Wake the agent every so often**. Choose 15 minutes, 30, 1 hour, 2, 4 or 8 hours, or
your own number of minutes (not under 15 minutes, not over a week), and say what it should do at each
wake. The box says how many wakes that is a day and how much of your plan they use.

- The head shows "Every hour, next 14:30" for an agent that has one, and the same words stand in the list.
  A press on them opens the box again, with **Change it**, **Pause**, **Go on**, **Wake now** and **Stop**.
  It also says who set it: you, or the agent itself.
- A wake is held, never lost, while the agent is in the middle of a turn, is condensing, is paused, or
  is being worked with at its own window. If the computer was off, the agent is woken once and the next
  time is the next one ahead; wakes that were missed are not made up.
- An agent that is not running is started by its wake only if you ticked **Also start it when it is not
  running**.

## Global and a project

Press Global, or a project's name, in the path. A browser that has stored nothing yet opens on Global.

- **Global** is a page of its own for what needs you and what goes on, with no right side. It starts
  with **For you**: what waits for you, as messages from the agents that asked, newest first. Press one
  and the box at the foot says who you are answering. With nothing waiting the part is not drawn.
  Under it stand what else waits for you (agents to start again after a restart, a program that has
  stopped, a first message that did not go out), then [Now](#now), one line for each agent with what it
  does, and [Since you last looked](#since-you-last-looked). The table of all things and the picture of
  them are not here: they are the two looks of the [Map](#map).
- **A project** has a switch of three, **With you | Table | Map**, and beside it a press, **Messages**,
  which opens the [Messages](#messages) place set to that project. **With you** is what is said to you or
  by you in the project: what is for you stands in it as messages and you answer in the box at the foot, or press
  **You decide** (the choice goes back to the agent) or **Later** (this evening, tomorrow, next week, or when it
  changes). What the agents say to each other is not here: it stands in **Messages**, the one home of the talks. The box writes to the one you wrote to last, else to the
  project's lead when it has one, else to everyone. The table is every thing of the project. The map is the project
  from the inside: its agents, and around each what it made, the newest nearest. What you chose is kept for each
  project in this browser.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/project-switch-dark.png">
  <img src="images/project-switch-light.png" alt="A project with the switch Conversation, Table and Map">
</picture>

*Made-up agents and words; the page is the real one.*

## The table

The table is the second look of the [Map](#map) place: press **Table** beside **Map** over the picture, and **Map**
again to go back. A project has its own table in its switch. One line for each thing, newest first. The head offers two orders for the last column, **Made** (when it was
made) and **Moved** (when something last happened to it). Each line: what it is called, who made it, the project (on Global only), what
kind it is and when. A press on a line opens its [story](#the-story-of-one-thing).

- **The title** is the writer's own headline where one was written. Otherwise it is the first whole thought of
  the words, in plain letters: a label in front (a heading, a branch and its hash), the ids inside, and words
  in capitals are taken out or made plain. Only what is shown changes: the story holds the whole text and
  search finds every word.
- **Kind**, **Made** and **Moved** at the head sort the whole list, not only what is on screen.
- **The groups** (Work, Changes, Messages, Agents and people, Knowledge, Suggestions) narrow it. They are the
  same chips as over the Map, and a group you chose stays chosen when you change between Table and Map.
- **Show also**: the table starts with what is open. Two buttons add the closed work and the notes that
  programs wrote (closed ones, and the handoff a hook leaves when an agent's memory is condensed), each with its
  number, and stay pressed. Many notes alike are one line; press it to see each.
- **Filter by words** is the box at the top of the table.
  It looks in everything, closed work too, and says so beside a line.
- **New since you last looked.** Where there is something new a line says how many, and a press shows only those;
  new lines carry a small dot. What you looked at last is kept for each place in this browser only, and moves
  on when you leave the page, never while you read.
- Long lists are read in as you scroll; nothing is paged.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/global-table-dark.png">
  <img src="images/global-table-light.png" alt="The Map place in its second look: the table of all things with its groups, a filter and the line of what is new">
</picture>

*Made-up agents and words; the page is the real one.*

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

## Now

Under **For you**, Global has a part **Now**: one row for each agent, its name and its project, and one
sentence on what it does now. The sentence is made by Osiris, not by the page, and it says one of a few
things: the agent **asks you** (and what), it **works** (and at what), it **waits** (and for whom or what), its
memory is being **condensed**, it is **paused**, or what it **last** said. An age stands in the first word,
for example "Asks you, 2 h:". Where the agent's own question already stands in For you, its row says only
that it asks, and since when. The rows with an agent that asks stand first. Press a row to open that agent. On
a phone a row holds two lines; the whole sentence is in the conversation. The agents that nobody runs stand
behind one line, **Not running**, and press open from it.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/global-now-dark.png">
  <img src="images/global-now-light.png" alt="Global: what waits for you, then Now with one row for each agent and its sentence">
</picture>

*Made-up agents and words; the page is the real one.*

## Since you last looked

Global has, under Now, a part with one line of what finished or failed since you last looked, and a table says
how many things are new (see above). Both are kept in this browser only.

## Search

The box at the top searches in this order: what is open (its own lines, work and mail, at once), mail, agents
(by a few letters of the name), then everything: settings, commands, threads, decisions and messages as the
server answers. A hit opens where it lives, and what it finds in the graph opens as a story. The address of the
page names the place, so Back and reload return to it.

What was said in conversations is searched too, newest first, a second's worth at a time while the box is open;
**Keep looking** goes further back. This covers the conversations of agents that run and of those that do not.
When the conversation of an agent that does not run is open, its own hits stand first under **In this
conversation**, over all its sessions, also those that only Osiris's copy still holds. A line that looks like it
holds a key or a password is not shown; the hit says so and still opens the place.

## Messages

Messages are the talks between you, agents and projects. They have a place of their own: **Messages** in the
rail (and in the bar at the bottom of a phone). Its list at the left holds the talks and nothing else; the chat
takes the rest of the page. There is no Messages view on Global, on a project or on an agent, and no Messages
tab at the right: one home, one list.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/global-messages-dark.png">
  <img src="images/global-messages-light.png" alt="The Messages place: a list of talks at the left, the chosen talk as a chat in the middle, one box at the foot">
</picture>

- **The list** at the left has Everything (all talks in one stream), then **Direct**: one talk for each pair
  of people, whichever projects they work in, and one for each group; then **Projects**, one for each project,
  under the heading of its system. A talk nobody has written in for two weeks stands behind one line, "Quiet".
  The name of a talk stands whole on the first line; under it are the last words and, at the right, a short
  time ("17 min", "2 h", "6 d"). What waits for you is a bold name and a number. A button, **System notices**,
  shows what programs wrote on their own, which never stands between people.
- **The chat** takes the rest: a round initial for each person, one head for what one person says within five
  minutes, a line for each day, short messages whole and long ones as their first whole sentences, up to about
  160 letters, that open with **Show all**. The same words sent to several people stand once. A small line says
  what a message answers, and a click on it goes there. In Everything, a click on a message goes to it in its own
  talk.
- **One box** at the foot writes into the chosen talk. It says who gets the words only where the title does not
  (a group or a project). The side with details is shut in this place.
- **Set to a project or an agent.** The head of a project and the head of an agent have a press, **Messages**.
  It opens this place with only that project's or that agent's talks, the name on a line of its own with **Show
  all talks** and **Back**. **Back** returns to the page you came from; **Show all talks** keeps you here and
  takes the choice away. Global has no such press: the rail is its way in.
- **On a phone** the list and the chat take turns. A press on a talk shows the chat; **Talks** at its top shows
  the list again.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="images/agent-messages-dark.png">
  <img src="images/agent-messages-light.png" alt="The Messages place set to one agent: its talks at the left and the chosen talk as a chat, with Show all talks and Back above the list">
</picture>

Words you send wait when they cannot go out: when the console is away or starting again, when the agent is
condensing its memory, or when it does not run (then it is started with them). They stand in the chat at once,
say what they wait for, and have **Take back** until they have gone out; they go out by themselves, once, and
are kept if the page is reloaded. Pictures and documents sent with words wait the same way.

<!-- Questions as cards: a section goes here, after Messages and before The right side. -->

## The right side

Four tabs, the same ones in the same order at a project and at an agent (Global has no right side; the
Table look of the Map place has the same four). The tab stays when you change level, and nothing on the
right side moves when you do.

| Tab | Holds |
|-----|-------|
| Files | the folder and its changes; for a project its worktrees, in the Table look each project as a line that opens onto its folders |
| Work | for you, going on, waiting, maybe done, put off |
| Running | helpers and commands, each with its time (one command stands above the box with its name, several are one line that opens this list); a finished one has a cross, Clear finished puts them all away, and Undo brings them back. A program that still runs though the session that started it is over stands under **Left over from sessions that are over**, with **End**, which asks first |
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

Everything in one picture, and the place of the table as well. **Map** in the rail opens it: the picture first, and
**Table | Map** at the right of its bar shows the same things as the [table](#the-table) instead. The groups,
the words and the projects you chose stay chosen when you change between the two, and the address of the page
says which one is open, so Back and a reload return to it. Drag to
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
- **The slider** at the foot shows the picture as it was at an earlier time. Beside it you choose how
  far back it goes: 14 days, 30 days, or All, from the first day on. The lines between agents count
  the messages of all the time you chose.
- **What is not drawn** is said under the picture with its number; press the number to see those things as a table.
- **Show all as dots** draws every single thing at once, with **Today**, **This week** and **Everything** to choose how far
  back. How the dots are laid out is a group in Settings.

## Backups

Opens over the current page. Sections: The copies (where your work is copied to), Going
back (what you could go back to, and proof that it works), Clearing out old copies (a plan
waits for your approval before anything is removed), Keys and recovery codes (nothing
secret is shown), and Steps that need you at this computer. Every step has a button here except
two that need a terminal: checking a recovery key by touch, and the rebuild probe.

## Settings

Opens over the current page. Menu: Appearance, This computer, then Agents and mail,
Background jobs, Filing suggestions, Keeping copies, Map, Outside services, Programs of Osiris,
Troubleshooting. Where chats condense is under This computer. One section failing to load never blanks the others. A setting is changed
on its row and saved with its own button. A risky one asks "Why are you changing this?"
and keeps your answer with the change. Details: [`REFERENCE.md`](REFERENCE.md).

## While the console is updated

Every update restarts the console, which takes some seconds. A request that comes meanwhile waits and is
answered as soon as the console is up again. Nothing is lost and nothing needs doing:

- The page keeps what it showed. A read that fails is tried again quietly after a moment, and the last
  good answer stands until a new one comes; only after a minute is it marked old.
- Words you send stand in the chat at once, say "Waits, goes out when the console is back", can be taken
  back, and go out by themselves, once and in order, when the console answers. They are kept if you reload
  the page. Pictures and documents wait the same way.
- Agents go on working: the console is only the window on them.
- What an agent writes comes back into the open chat by itself when the console is up again.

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
side, with a way back to the list. The bar at the bottom has the three places, Agents, Messages and Map. A story opens over the page it was pressed on, with Before and After on a
row of their own. In a table the key and the status are left out so the summary has the width. The conversation and the
table work the same, with things to press large enough for a thumb. **Map** there is the
same picture, held upright: two fingers bring it nearer, a tap goes one step in, and a story, a conversation or
**Details** opens over it, with **Back** at the top. What a thing is tied to stands under it in one column. **Every
dot** needs a wider screen.

## The program itself

In the Work tab of Global, a line stands only when something needs doing: the login ends soon or ran
out, an agent runs an older Claude Code than the one installed, or a newer Claude Code is published
than the one installed (both numbers, and the command to type in a terminal, with **Copy**). When
the newest is installed there is no line, whatever the last try to update said. The newest version is
read once a day from the makers' public address (a plain GET that carries nothing about this
computer); **Look again** reads it, and the login, at once. Nothing is signed in, updated or
restarted from here.
