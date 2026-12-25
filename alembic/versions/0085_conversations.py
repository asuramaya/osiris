"""Conversations: a place for messages to be read together, beside the mail that already exists.

Only new tables and empty columns. No existing row is rewritten: an old exchange (the first
message and every reply under it) is read as a conversation without one being written.

  conversations          title, project, private or for the whole project, finished or open
  conversation_people    who is in it
  message_addressees     the people one message NAMES (one row, not copies); only they are owed it
  fleet_messages         conversation_id (empty for old mail), event (an automatic notice),
                         multi (the row names more than one person)

Revision ID: 0085
Revises: 0084
"""
from alembic import op

revision = "0085"
down_revision = "0084"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # a number series of its own, far above any mail number, so a conversation and an old
    # exchange (named by its first message) can never be mistaken for each other
    op.execute("CREATE SEQUENCE IF NOT EXISTS conversations_id_seq START 1000000000")
    op.execute("""
        CREATE TABLE IF NOT EXISTS conversations (
            id          bigint PRIMARY KEY DEFAULT nextval('conversations_id_seq'),
            title       text,
            project     text,
            kind        text NOT NULL DEFAULT 'private' CHECK (kind IN ('private', 'project')),
            work        text,
            state       text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'finished')),
            exchange_id bigint,
            pair        text,
            created_by  text,
            created_at  timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz
        )""")
    # one standing conversation per project; one conversation per old exchange it continues
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS conversations_standing "
               "ON conversations (project) WHERE kind = 'project'")
    # the one standing conversation of two people (their keys, sorted): where mail that names
    # no conversation goes
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS conversations_pair "
               "ON conversations (pair) WHERE pair IS NOT NULL")
    op.execute("CREATE UNIQUE INDEX IF NOT EXISTS conversations_exchange "
               "ON conversations (exchange_id) WHERE exchange_id IS NOT NULL")
    op.execute("""
        CREATE TABLE IF NOT EXISTS conversation_people (
            conversation_id bigint NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
            agent_id        text NOT NULL,   -- a seat where there is one, else the agent
            joined_at       timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (conversation_id, agent_id)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS conversation_people_agent "
               "ON conversation_people (agent_id)")
    op.execute("""
        CREATE TABLE IF NOT EXISTS message_addressees (
            message_id bigint NOT NULL REFERENCES fleet_messages(id) ON DELETE CASCADE,
            agent_id   text NOT NULL,
            PRIMARY KEY (message_id, agent_id)
        )""")
    op.execute("CREATE INDEX IF NOT EXISTS message_addressees_agent "
               "ON message_addressees (agent_id)")
    op.execute("ALTER TABLE fleet_messages ADD COLUMN IF NOT EXISTS conversation_id bigint")
    op.execute("ALTER TABLE fleet_messages ADD COLUMN IF NOT EXISTS event boolean "
               "NOT NULL DEFAULT false")
    op.execute("ALTER TABLE fleet_messages ADD COLUMN IF NOT EXISTS multi boolean "
               "NOT NULL DEFAULT false")
    # an old exchange is every message with thread_id = its first message, or that message
    op.execute("CREATE INDEX IF NOT EXISTS fleet_messages_exchange "
               "ON fleet_messages (thread_id) WHERE thread_id IS NOT NULL")
    op.execute("CREATE INDEX IF NOT EXISTS fleet_messages_conversation "
               "ON fleet_messages (conversation_id, id) WHERE conversation_id IS NOT NULL")


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS fleet_messages_conversation")
    op.execute("DROP INDEX IF EXISTS fleet_messages_exchange")
    op.execute("ALTER TABLE fleet_messages DROP COLUMN IF EXISTS multi")
    op.execute("ALTER TABLE fleet_messages DROP COLUMN IF EXISTS event")
    op.execute("ALTER TABLE fleet_messages DROP COLUMN IF EXISTS conversation_id")
    op.execute("DROP TABLE IF EXISTS message_addressees")
    op.execute("DROP TABLE IF EXISTS conversation_people")
    op.execute("DROP TABLE IF EXISTS conversations")
    op.execute("DROP SEQUENCE IF EXISTS conversations_id_seq")
