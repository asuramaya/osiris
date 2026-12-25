"""agent_wakes.woken: the address a wake was for, when it is not the message's own addressee.

A message that names several people wakes each of them once; the later people's wakes are filed
under a number of their own, and this says who was woken, so the per-seat and per-pair brakes can
count them. Empty for every older wake and for the first person of a message.

Revision ID: 0086
Revises: 0085
"""
from alembic import op

revision = "0086"
down_revision = "0085"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE agent_wakes ADD COLUMN IF NOT EXISTS woken text")


def downgrade() -> None:
    op.execute("ALTER TABLE agent_wakes DROP COLUMN IF EXISTS woken")
