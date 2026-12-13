"""An assistant turn's plan: a Coder turn's latest `plan` (ACP's plan update), stored with the
turn so a reopened chat shows it, as the live snapshot already does. Null for every other turn.

A column on `app.agent_turns`, under that table's existing owner-only row-level security.

Revision ID: 0294
Revises: 0293
Create Date: 2026-12-12
"""

from alembic import op

revision = "0294"
down_revision = "0293"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("ALTER TABLE app.agent_turns ADD COLUMN plan jsonb")


def downgrade() -> None:
    op.execute("ALTER TABLE app.agent_turns DROP COLUMN plan")
