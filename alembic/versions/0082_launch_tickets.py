"""launch_tickets: one row per seat launch, from before the session exists until it checks in.

A launch used to reserve its seat with a row in agent_mounts, under a folder name no session
ever has. That row is swept as stale by two housekeeping jobs, and a session checking in under
its own folder never matched it. A ticket is its own record: housekeeping leaves it alone, it
is redeemed once, and one that is never redeemed can be shown to the operator.

Revision ID: 0082
Revises: 0081
"""
from alembic import op

revision = "0082"
down_revision = "0081"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "CREATE TABLE launch_tickets ("
        " ticket text PRIMARY KEY,"
        " seat_id text NOT NULL,"
        " agent_id text NOT NULL,"
        " office text NOT NULL,"
        " project text,"
        " created_at timestamptz NOT NULL DEFAULT now(),"
        " session text,"            # first 8 characters of the session id, once known
        " checked_in_at timestamptz,"
        " failed_at timestamptz)")
    op.execute("CREATE INDEX launch_tickets_agent ON launch_tickets (agent_id)")
    op.execute("CREATE INDEX launch_tickets_created ON launch_tickets (created_at)")


def downgrade() -> None:
    op.execute("DROP TABLE launch_tickets")
