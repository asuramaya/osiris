<!-- topic: concepts -->

# The Composer

A **composition** is a saved, forkable op-tree over the graph. It is how a question
becomes something a person can save, run, share and fork. The code is
`src/orchestrator/compositions.py`; the op-tree is plain JSON, and the module's own
docstring is the full grammar.

The design follows two familiar models: the object-set operations of a data platform
(filter, follow a link, set algebra, aggregate, order, take) and a notes database's
filters, relations and rollups. Both land on the same small vocabulary.

## A closed set of ops, plus Functions

The op set is small and closed. Anything it cannot express is a **Function**: named,
registered logic that a composition refers to by name with `{"op":"function"}`. A new
need becomes a Function, not a new op.

| Op | Does |
|----|------|
| `subject` | the object in focus |
| `these` | inside a `group`: the objects of the current section |
| `select {object_type, where}` | objects matching property conditions (or a scoped list) |
| `traverse {from, direction, hops, link_type}` | follow links to related objects |
| `collect {from, properties, transform}` | the values of properties over a set |
| `subtract {left, right}` | values in the left set and not in the right |
| `union {sets}` / `intersect {sets}` | combine sets, or keep what is in all of them |
| `aggregate {from, group_by[], metric}` | group, and compute a metric per group |
| `order {from, by, dir}` / `take {n}` | rank and cut to the first n |
| `table {from, columns, row_action}` | one row per object: properties, rollups over a link, or a Function's field; a row can carry an action button |
| `group`, `sections`, `bundle` | one section per distinct value, a page of titled parts, a set collapsed into ranked, counted groups |
| `function {name, args}` | call a registered Function |

`select`'s `where` tests a property with `eq`, `contains`, `matches_all` (every word
present, in any order), `lt`, `gt`, `present` or `absent`. The same test is shared by
lenses and watch evaluation. `aggregate` takes up to three `group_by` property names and a metric
`{type, field}`, where `type` is `count`, `sum`, `avg`, `min`, `max` or `cardinality`.
Value transforms for `collect` are a small named registry (`identity`, `country`, `lower`).

## Limits

- `traverse` follows at most 3 hops.
- `aggregate` takes at most 3 `group_by` dimensions.
- `group` nests at most 3 levels.
- The op set stays closed.

## What it does not do

- **No join and no SQL.** Relating two sets is `intersect` or a `traverse` over a link.
  Matching a person against a watchlist is a Function (fuzzy name match) or resolution
  that creates a link first.
- **No formula language.** Logic lives in named Python Functions, not in a small
  interpreter kept inside the op-tree.
- **No vector search op.** If it is ever needed, it is a Function.

## Read-models

Every opinionated read-model is a composition. `operational-vs-disclosed-geography` is a pure op-tree. Others
keep their precision in a registered Function: `coinvest` (merge-aware grouping
and a platform-degree filter), `subject_report` (a computed evidence tier),
`screen_network` (fuzzy and shared-identifier watchlist match), and the Functions behind
the console's own pages. List them with the `list_functions` tool.

## Compositions as saved objects

A composition is stored in the `compositions` table: named, forkable and shareable.
A **watch** is a composition with a tripwire; a **lens** runs on demand. The defaults
ship as templates that can be forked. Use the `composition` tool, or
`osiris composition list|run|run-spec|save`.
