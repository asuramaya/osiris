"""One conversation for each project, one for each pair of projects.

A message between two agents of one project is in that project's conversation, a message between two
projects is in their pair (kind 'pair', the two names always in the same order), and what an agent
and the operator say to each other is in the agent's project conversation. message_moves records where
each message was before it was regrouped, so the regrouping can be put back. Nothing is deleted.

Revision ID: 0088
Revises: 0087
"""
from alembic import op

revision = "0088"
down_revision = "0087"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_kind_check")
    op.execute("ALTER TABLE conversations ADD CONSTRAINT conversations_kind_check "
               "CHECK (kind IN ('private', 'project', 'notices', 'pair'))")
    op.execute(
        "CREATE TABLE IF NOT EXISTS message_moves ("
        " message_id bigint PRIMARY KEY, from_conversation bigint, to_conversation bigint NOT NULL,"
        " moved_at timestamptz NOT NULL DEFAULT now())")
    op.execute("CREATE INDEX IF NOT EXISTS message_moves_from ON message_moves (from_conversation)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS message_moves")
    op.execute("UPDATE conversations SET kind = 'private' WHERE kind = 'pair'")
    op.execute("ALTER TABLE conversations DROP CONSTRAINT IF EXISTS conversations_kind_check")
    op.execute("ALTER TABLE conversations ADD CONSTRAINT conversations_kind_check "
               "CHECK (kind IN ('private', 'project', 'notices'))")
