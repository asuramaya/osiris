# Contributing

Osiris is open source (AGPL-3.0) and built in the open, by one maintainer. The most useful
contribution right now is **using it and opening an issue** with what broke, what was wrong or
what was missing. Please open an issue before you send a large pull request, so that no work is
wasted on something that does not fit.

## Run it

You need Linux or macOS, Docker, and [uv](https://docs.astral.sh/uv/) (it brings Python 3.12).

```bash
git clone https://github.com/asuramaya/osiris.git
cd osiris
uv sync --group full
```

To run Osiris itself, follow [`docs/INSTALL.md`](docs/INSTALL.md). The tests do not need a running
Osiris: they start their own Postgres and Redis in Docker and remove them afterwards.

## The checks

Every change must keep all three green:

```bash
uv run ruff check src tests
uv run mypy --strict src
uv run pytest
```

`scripts/check_all.sh` runs all three. The tests run on the maintainer's own computer, not on GitHub: runs there
cost money, so GitHub asks for no test check before a pull request is merged. The same checks on GitHub are
started by hand when they are wanted.

While you work, run only the test files you touch, for example `uv run pytest tests/test_home.py`.
The whole set takes long.

Some tests need more than Docker:

- Node.js: tests of the page scripts.
- `zstd` and `restic`: tests of session files and of backups.
- Chromium: tests that open the console in a browser. Install it with
  `uv run playwright install --with-deps chromium`.
- A few tests expect the checkout, or a link to it, at `~/code/osiris`, where the systemd service
  files look for it.

Tests run against a real Postgres and a real Redis. The kernel's promises (writing twice changes
nothing, one worker claims a job, merges can be followed) only mean something against a real
database. Do not add SQLite and do not mock the database.

## Rules for the design

A pull request that breaks one of these is not merged:

- **The kernel imports no connector.** Connectors depend on the Actions API, never the other way
  round. See [`ARCHITECTURE.md`](ARCHITECTURE.md).
- **Every fact has a source and a grade.** Each assertion and link carries an evidence class
  (`src/parsers/evidence.py`) and where it came from. No bare confidence numbers.
- **People are never merged automatically.** Other matches are exact or reviewed. A wrong merge is
  worse than no merge.
- **Reads follow merges.** A query over raw links must include every record that was merged into
  the one it asks about, or it silently loses data.
- **No silent limits.** If something is cut off (a top ten, a sample, no retry), say so in the
  result or the log.

## Adding a connector

A new keyless public source is the easiest contribution. Follow `src/ingest/gleif.py` or
`src/ingest/orgbook.py`:

- a pure `parse_*` function,
- a `search_*` or `fetch_*` function, the only part that uses the network,
- an `ingest_*` function that writes through the Actions API with an evidence class,
- an `aim_*` function to start it, and a `main()` for the command line,
- a test that runs the parser and the ingest on a stored example, without the network.

Then list it in `src/orchestrator/sources.py`. Respect the source's rate limits and terms, and add
its license to the table in [`RESPONSIBLE_USE.md`](RESPONSIBLE_USE.md).
