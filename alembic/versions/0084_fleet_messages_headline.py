"""fleet_messages.headline: one plain sentence for a question sent to the operator, written by
the agent that asks. Empty for every message that has none, and for all older ones.

Adding an empty column rewrites no row.

Revision ID: 0084
Revises: 0083
"""
from alembic import op

revision = "0084"
down_revision = "0083"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE fleet_messages ADD COLUMN IF NOT EXISTS headline text")


def downgrade() -> None:
    op.execute("ALTER TABLE fleet_messages DROP COLUMN IF EXISTS headline")
