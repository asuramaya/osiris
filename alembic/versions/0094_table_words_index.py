"""What things are called and what is written about them, in an index of their words.

So the table's filter finds a rare word without reading every text.

Two of them, built CONCURRENTLY like the one for the mail's words (0091), and only where the
database has the trigram extension. Without them the filter finds the same things, slower.

Revision ID: 0094
Revises: 0093
"""
import sqlalchemy as sa
from alembic import op
from src.db.concurrent_index import create_index_concurrently, drop_index_concurrently

revision = "0094"
down_revision = "0093"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if op.get_bind().execute(
            sa.text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")).scalar():
        create_index_concurrently(
            op, "assertions_words", "assertions_hot",   # every current row stands there
            "USING gin ((value #>> '{}') gin_trgm_ops) "
            "WHERE is_current AND name IN ('name', 'summary', 'title', 'rationale')")
        create_index_concurrently(
            op, "objects_canonical_words", "objects", "USING gin (canonical gin_trgm_ops)")


def downgrade() -> None:
    drop_index_concurrently(op, "objects_canonical_words")
    drop_index_concurrently(op, "assertions_words")
