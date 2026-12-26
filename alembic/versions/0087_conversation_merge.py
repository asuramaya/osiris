"""Conversations can be joined into one another, and notices from programs have a place of their own.

merged_into / merged_at / merged_note: an emptied conversation stays as a pointer to the one that
took its messages, with what is needed to put it back. kind 'notices' is the one quiet list of
what programs wrote, for a project. Only new columns and a wider check; no row changes.

Revision ID: 0087
Revises: 0086
"""
from alembic import op

revision = "0087"
down_revision = "0086"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS merged_into bigint")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS merged_at timestamptz")
    op.execute("ALTER TABLE conversations ADD COLUMN IF NOT EXISTS merged_note jsonb")
    op.execute("ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_kind_check")
    op.execute("ALTER TABLE conversations ADD CONSTRAINT conversations_kind_check "
               "CHECK (kind IN ('private', 'project', 'notices'))")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS conversations_notices "
               "ON conversations (project) WHERE kind = 'notices'")
    op.execute("CREATE INDEX IF NOT EXISTS conversations_merged "
               "ON conversations (merged_into) WHERE merged_into IS NOT NULL")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS conversations_merged")
    op.execute("DROP INDEX IF EXISTS conversations_notices")
    op.execute("UPDATE conversations SET kind = 'private' WHERE kind = 'notices'")
    op.execute("ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_kind_check")
    op.execute("ALTER TABLE conversations ADD CONSTRAINT conversations_kind_check "
               "CHECK (kind IN ('private', 'project'))")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS merged_note")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS merged_at")
    op.execute("ALTER TABLE conversations DROP COLUMN IF EXISTS merged_into")
