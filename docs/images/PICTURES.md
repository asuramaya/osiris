# Pictures the console guide needs

One script takes them all again, light and dark, from made-up data only:
`uv run python scripts/take_console_pictures.py` (it needs the browser the tests use). The pictures are not
kept in the repository until the round that shows the plain titles, the project map and the phone is main.

The two pictures in this folder show the Agents page with made-up agents. The guide would be clearer with
the pictures below. None may show real data: take each from the stub console that the browser tests build
(`tests/test_navigation_ui.py`, the helper `_console`, which serves made-up agents, work and mail), or from a
throwaway home and database, in both the light and the dark theme, 1440 px wide, and one at 390 px where marked.

| Picture | Shows | Made-up data to use |
|---------|-------|---------------------|
| `console` | The first picture of the guide: the list of agents by project with how full each memory is, one agent's conversation, and its project's work with the bar of going on, waiting and maybe done | a made-up kitchen, a weather station and a home page; six people, two questions that wait, five work items |
| `global-table` | Global: the For you part, the switch Table and Map, the table with its groups, the filter box and the line "new since you last looked" | the stub console's agents and work, with a few lines made newer than the stored "last looked" |
| `global-map` | Global as a map: clouds, agents round them, lines between pairs | the same stub, three made-up projects |
| `project-switch` | A project with Conversation, Table and Map in the switch | one made-up project |
| `story` | The story of a decision: asked, answered, changed (files by name), Before and After, the conversation at that moment | the `_STORY` example in `tests/test_navigation_ui.py`, with a made-up conversation at the side |
| `story-other` | The story of a thing that is not a decision (a reference), with its links in words | the `_THING` example in the same file |
| `name-in-chat` | A conversation with one name drawn as a link | a made-up agent text that names a made-up decision |
| `phone-story` (390 px) | A story on a phone, Before and After on a row of their own | as `story` |
