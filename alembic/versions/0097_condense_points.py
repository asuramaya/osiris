"""Condense points: where Osiris asks a chat to hand over and condense, for one agent or one model.

`tokens` null is Automatic (the default point). A point is changed in place; nothing is deleted.

Revision ID: 0097
Revises: 0096
"""
from alembic import op

revision = "0097"
down_revision = "0096"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS condense_points (
            scope   text        NOT NULL CHECK (scope IN ('model', 'agent')),
            key     text        NOT NULL,
            tokens  integer     CHECK (tokens IS NULL OR tokens >= 100000),
            set_by  text        NOT NULL,
            set_at  timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (scope, key)
        )""")


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS condense_points")
