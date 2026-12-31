"""A chat's Read answers aloud switch, moved off Server settings → Voice.

The owner, 2026-12-31: "The read answers aloud toggle should actually be moved out of the voice
and server settings and be moved into session settings of a given session." The play button on
a chat's answers and the wall speaking its turns follow that chat's switch. Every chat that
exists takes the global switch's value as it stands, so nothing changes until the owner flips
one; a new chat starts on. A column on the chat's own row, so its RLS policy and grant cover it.

Revision ID: 0441
Revises: 0440
Create Date: 2026-12-31
"""

from alembic import op

revision = "0441"
down_revision = "0440"
branch_labels = None
depends_on = None

# The global switch read only an explicit true as on (settings_store.brain_read_aloud). Named so
# the integration test runs the same statement over seeded rows.
BACKFILL_READ_ALOUD = """
UPDATE app.agent_sessions SET read_aloud = false
WHERE NOT EXISTS (
    SELECT 1 FROM app.settings WHERE key = 'brain_read_aloud' AND value = 'true'::jsonb
)
"""


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions ADD COLUMN read_aloud boolean NOT NULL DEFAULT true")
    op.execute(BACKFILL_READ_ALOUD)


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN read_aloud")
