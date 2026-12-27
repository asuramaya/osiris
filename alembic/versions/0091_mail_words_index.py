"""The words of the mail in an index, so a rare word is found without reading every message.

Only where the database has the trigram extension; without the index the search still finds the
same messages, slower.

Built CONCURRENTLY, outside the transaction: writing and reading mail go on while it is made (it
took 14 s and 40 MB on 27,000 messages). A build that is broken off (a cancel, a restart) leaves
an index of this name that Postgres marks not valid and never uses, and "if not exists" would keep
it: `create_index_concurrently` looks for one first (pg_index.indisvalid), drops it and builds
again, so running the migrations once more mends it.

Revision ID: 0091
Revises: 0090
"""
import sqlalchemy as sa
from alembic import op
from src.db.concurrent_index import create_index_concurrently, drop_index_concurrently

revision = "0091"
down_revision = "0090"
branch_labels = None
depends_on = None

_INDEX = "fleet_messages_words"


def upgrade() -> None:
    if op.get_bind().execute(
            sa.text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")).scalar():
        create_index_concurrently(op, _INDEX, "fleet_messages", "USING gin (body gin_trgm_ops)")


def downgrade() -> None:
    drop_index_concurrently(op, _INDEX)
