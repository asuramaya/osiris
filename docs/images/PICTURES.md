# Pictures of the console guide

One script takes them all again, light and dark, from made-up data only:
`uv run python scripts/take_console_pictures.py` (it needs the browser the tests use). The pictures are
kept in this folder and shown in `docs/CONSOLE.md`; take them again when a page they show has changed.

None may show real data: the script takes each from the stub console that the browser tests build
(`tests/test_navigation_ui.py`, the helper `_console`, which serves made-up agents, work and mail), in both
the light and the dark theme, 1440 px wide, and at 390 px where marked.

| Picture | Shows | Made-up data to use |
|---------|-------|---------------------|
| `console` | The first picture of the guide: the list of agents by project with how full each memory is, one agent's conversation, and its project's work with the bar of going on, waiting and maybe done | a made-up kitchen, a weather station and a home page; six people, two questions that wait, five work items |
| `global-table` | The Map place in its second look: the switch Table and Map, the table with its groups, the filter box and the line "new since you last looked" | the stub console's agents and work, with a few lines made newer than the stored "last looked" |
| `global-now` | Global: the For you part, then Now with one row for each agent and the sentence the server gives for it, and the fold "Not running" (`global-now-phone`, 390 px, is the same on a phone) | the made-up people of the first picture, with the sentences of `_says` in `scripts/take_console_pictures.py` |
| `global-map` | The Map place in its first look, everything as a map: clouds with their names, agents round them, lines between pairs, a system of projects | eight made-up projects, three of them one system |
| `project-map` | A project from the inside: its agents and round each what it made | one made-up project with three agents and 460 things |
| `map-ties` | One thing in the middle with what it is tied to, its story at the right | the `_STORY` example and five made-up ties |
| `project-switch` | A project with Conversation, Table and Map in the switch | one made-up project |
| `story` | The story of a decision: asked, answered, changed (files by name), Before and After, the conversation at that moment | the `_STORY` example in `tests/test_navigation_ui.py`, with a made-up conversation at the side |
| `story-other` | The story of a thing that is not a decision (a reference), with its links in words | the `_THING` example in the same file |
| `name-in-chat` | A conversation with one name drawn as a link | a made-up agent text that names a made-up decision |
| `phone-map` (390 px) | The Map on a phone, upright | as `global-map` |
| `global-messages` | The Messages place: the list of talks (Direct, Projects), one talk as a chat with an answer line and a long message, the box at the foot | made-up talks and turns in `scripts/take_console_pictures.py` |
| `agent-messages` | The Messages place set to one agent from its head (Show all talks and Back above the list): its talks and the chosen one, with the box | as `global-messages` |
| `phone-story` (390 px) | A story on a phone, Before and After on a row of their own | as `story` |
| `not-running` | An agent that does not run: its row with Start, its conversation read from the file, the head "Not running, last at work", the box that says sending starts it | a made-up home page agent (Gil) with a short conversation, in the stub console of the first picture |
