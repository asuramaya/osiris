"""Wake periods: an agent woken again and again by the system, set by the operator or by itself.

One live row for each seat (a partial unique index); a stop sets `ended_at` and deletes nothing.
`next_at` moves in the same statement that claims a time, so a time is never used twice.

Revision ID: 0096
Revises: 0095
"""
from alembic import op

revision = "0096"
down_revision = "0095"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS wake_periods (
            id               bigserial PRIMARY KEY,
            seat_id          text        NOT NULL,
            period_secs      integer     NOT NULL CHECK (period_secs >= 900),
            brief            text        NOT NULL,
            next_at          timestamptz NOT NULL,
            paused_at        timestamptz,
            paused_by        text,
            hold_until       timestamptz,
            start_if_stopped boolean     NOT NULL DEFAULT false,
            last_fired_at    timestamptz,
            last_message_id  bigint,
            set_by           text        NOT NULL,
            set_at           timestamptz NOT NULL DEFAULT now(),
            ended_at         timestamptz,
            ended_by         text
        )""")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS wake_periods_one_live_per_seat "
               "ON wake_periods (seat_id) WHERE ended_at IS NULL")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS wake_periods")
