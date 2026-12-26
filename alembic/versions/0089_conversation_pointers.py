"""Where an old conversation pointed before the regrouping, so an undo restores it.

Revision ID: 0089
Revises: 0088
"""
from alembic import op

revision = "0089"
down_revision = "0088"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE TABLE IF NOT EXISTS conversation_pointers ("
               " conversation_id bigint PRIMARY KEY, was_merged_into bigint)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS conversation_pointers")
