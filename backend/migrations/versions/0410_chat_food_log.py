"""A chat's Food log switch, a part of Health statistics (agent/health_pass.py).

The owner, 2026-12-27: "let's add it as a separate toggle. And it'll be a subsetting of health,
meaning if health is allowed then all food is allowed … default to on all the time." So
`food_log` lets a chat read the food log even while its Health statistics are off, and starts
on for every chat, the ones that exist included. A column on the chat's own row, so its
existing RLS policy and grant cover it.

Revision ID: 0410
Revises: 0409
Create Date: 2026-12-27
"""

from alembic import op

revision = "0410"
down_revision = "0409"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions ADD COLUMN food_log boolean NOT NULL DEFAULT true")


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_sessions DROP COLUMN food_log")
