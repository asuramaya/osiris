"""What a message was last told about its wake, and when its sender was told it did not arrive.

Revision ID: 0090
Revises: 0089
"""
from alembic import op

revision = "0090"
down_revision = "0089"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE fleet_messages ADD COLUMN IF NOT EXISTS dispatch_detail text")
    op.execute("ALTER TABLE fleet_messages ADD COLUMN IF NOT EXISTS undelivered_told_at "
               "timestamptz")


def downgrade() -> None:
    op.execute("ALTER TABLE fleet_messages DROP COLUMN IF EXISTS undelivered_told_at")
    op.execute("ALTER TABLE fleet_messages DROP COLUMN IF EXISTS dispatch_detail")
