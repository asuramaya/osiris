"""A lookup by state: which objects currently say is_handoff, owner or status, without
reading every object of the type.

The orient pulse, the open-handoff list and the fleet map each asked "which Threads are owned by
the operator / open / a handoff" by walking every Thread and Decision and reading its newest
value (60,000 to 100,000 look-ups in a project that large; measured 0.2 to 3 seconds each). This
index answers the first half (which objects have a current row with that value) in one
seek; the readers still check the winning value, so what they say is unchanged. Only these
three short-valued names, and only the first 200 characters of the value, so no write can ever
meet the index's row size limit.

Built CONCURRENTLY: it blocks no reader and no writer, only other changes to this table's
indexes, and cannot run inside a transaction, hence its own block.

Revision ID: 0083
Revises: 0082
"""
from alembic import op

revision = "0083"
down_revision = "0082"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS assertions_state_idx ON assertions_hot "
            "(name, left(value #>> '{}', 200), object_id) "
            "WHERE is_current AND name IN ('is_handoff', 'owner', 'status')")


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS assertions_state_idx")
