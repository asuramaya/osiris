"""Every session an agent works in, with the file of its transcript and the time from and to.

An agent's own `session` fact names only the first session it was mounted in; a resumed session
writes to another file, so a thing the agent made later could not be traced to its place in a
conversation. One row per (agent, session): written when the agent mounts or the watch of the
transcripts sees the session, and, for the past, derived from the transcripts themselves (the
line that says "mounted as <agent>"), marked `derived`. Nothing old is rewritten.

Revision ID: 0093
Revises: 0092
"""
from alembic import op

revision = "0093"
down_revision = "0092"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE IF NOT EXISTS agent_sessions (
            agent_id    text        NOT NULL,
            harness     text        NOT NULL DEFAULT 'claude-code',
            session_id  text        NOT NULL,
            source_path text,
            from_at     timestamptz NOT NULL,
            to_at       timestamptz,
            derived     boolean     NOT NULL DEFAULT false,
            PRIMARY KEY (agent_id, harness, session_id)
        )
        """
    )
    op.execute("CREATE INDEX IF NOT EXISTS agent_sessions_session "
               "ON agent_sessions (harness, session_id)")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS agent_sessions")
