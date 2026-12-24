"""Mark the chats the phone's power-button sheet starts.

docs/plans/PHONE_ASSISTANT_PLAN.md. The owner wanted those chats to wear an "assistant" pill in
the Chats list. They stay `origin = 'pwa'`: that origin is what makes a chat his to talk in,
searchable later and on the panel's Recent list (0347, 0351, 0375's CHECK), and a chat from the
sheet is all of those. So the mark is a flag of its own, not a new origin.

Revision ID: 0383
Revises: 0382
Create Date: 2026-12-24
"""

from alembic import op

revision = "0383"
down_revision = "0382"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.agent_sessions ADD COLUMN from_assistant boolean NOT NULL DEFAULT false"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN from_assistant")
