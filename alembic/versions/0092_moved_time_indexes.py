"""Time indexes on assertions and links, so "last moved" is read from the end by time.

The Map's table can be sorted by when an object last moved: the newest assertion about it or
link from or to it. Nothing is stored per object; the newest events are read from the end of
these three indexes (measured on a copy of 88,000 objects, 680,000 assertions, 390,000 links:
a page of 50 in 3 to 10 ms warm with them, 180 to 230 ms without; sizes 10 MB, 3.6 MB and
8.4 MB; the extra cost of a write was not measurable above the noise of a loaded machine).

Built CONCURRENTLY, outside the transaction, so writing goes on while they are made; a broken
build is dropped and made again (see `src/db/concurrent_index.py`).

Revision ID: 0092
Revises: 0091
"""
from alembic import op
from src.db.concurrent_index import create_index_concurrently, drop_index_concurrently

revision = "0092"
down_revision = "0091"
branch_labels = None
depends_on = None

_INDEXES = (
    ("assertions_hot_created_idx", "assertions_hot"),
    ("assertions_cold_created_idx", "assertions_cold"),
    ("links_created_idx", "links"),
)


def upgrade() -> None:
    for name, table in _INDEXES:
        create_index_concurrently(op, name, table, "(created_at DESC)")


def downgrade() -> None:
    for name, _table in _INDEXES:
        drop_index_concurrently(op, name)
