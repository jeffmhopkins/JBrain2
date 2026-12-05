"""Per-slot context fill: agent_sessions gains `context_slots`, each KV slot the chat engaged
mapped to its latest {used, window}, so tapping the composer's context meter lists the chat
slot, the scheduled slot a plan step ran in and the research slot the sub-agents shared, each
against its own cap. NOT NULL with an empty default: a pre-feature chat lists nothing until
its next turn. Owner-only is_owner() RLS is inherited from the table, unchanged.

Revision ID: 0277
Revises: 0276
Create Date: 2026-12-05
"""

from alembic import op

revision = "0277"
down_revision = "0276"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "ALTER TABLE app.agent_sessions ADD COLUMN context_slots jsonb NOT NULL DEFAULT '{}'"
    )


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN context_slots")
