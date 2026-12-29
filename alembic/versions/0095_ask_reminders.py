"""One reminder for a question that waited two hours: what a message needs to be reminded once.

`reminded_at` is the one reminder a question gets (never a second, and a restart of the services
does not forget it); `awake_waited_secs` is how long it has waited while the services were running,
so the hours the computer was off do not count.

Revision ID: 0095
Revises: 0094
"""
from alembic import op

revision = "0095"
down_revision = "0094"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE fleet_messages ADD COLUMN IF NOT EXISTS reminded_at timestamptz")
    op.execute("ALTER TABLE fleet_messages ADD COLUMN IF NOT EXISTS "
               "awake_waited_secs integer NOT NULL DEFAULT 0")


def downgrade() -> None:
    op.execute("ALTER TABLE fleet_messages DROP COLUMN IF EXISTS awake_waited_secs")
    op.execute("ALTER TABLE fleet_messages DROP COLUMN IF EXISTS reminded_at")
